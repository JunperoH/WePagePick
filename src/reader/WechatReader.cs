using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using AE=System.Windows.Automation.AutomationElement;

public class Options {
    public int client{get;set;}
    public int selectedWindow{get;set;}
    public string url{get;set;}
    public string expectedAccount{get;set;}
    public bool whole{get;set;}
    public bool listOnly{get;set;}
    public string start{get;set;}
    public string end{get;set;}
    public bool background{get;set;}
    public bool images{get;set;}
    public string[] titleWords{get;set;}
    public string[] retained{get;set;}
    // A null selection means a new run. Even an empty selection must never
    // broaden a retry to a full account download.
    public string[] targets{get;set;}
    public string expectedPublisher{get;set;}
    public bool allWords{get;set;}
}
public class Paragraph {public string kind,value; public Paragraph(string k,string v){kind=k;value=v;}}
public class Story {
    public string type="article",title="",account="",url="",published="",read="",readSource="",measured="";
    public string bylineRaw="",bodyNote="";
    public List<Paragraph> parts=new List<Paragraph>();
    public Dictionary<string,string> metrics=new Dictionary<string,string>();
    public int missing,images;
    public bool gallery,listDate;
}
internal class Card {
    public string title,stamp,read,like,token,caption;
    public int fromEnd;
    public AE element;
}
internal class Catalog {
    public List<Card> items=new List<Card>();
    public readonly List<KeyValuePair<AE,int>> folded=new List<KeyValuePair<AE,int>>();
    public AE more,tail;
    public bool end,older,incremental;
    public int processed,unresolved;
    public string edge="",lastLabel="",warning="";
    public Dictionary<string,int> ordinals=new Dictionary<string,int>();
    public string Cursor {get{return processed+"|"+edge+"|"+lastLabel;}}
}
internal class Reader {
    static JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=32000000};
    static Options opts;
    static string account="",accountKey="",stopBefore="",stopAfter="";
    static bool hasPhotos;
    static ReadingWindow keeper;
    static volatile bool cancelled;
    static void Guard(){
        if(cancelled)throw new OperationCanceledException();
        if(keeper!=null)keeper.Check();
    }
    static bool OpenPublic(AE page,AE control,int fromEnd=0){
        Guard();
        return keeper==null?Desktop.Invoke(control):QuietAction.Invoke(page,control,Guard,fromEnd);
    }
    static List<AE> Pages(bool full=false){
        Guard();
        var pages=Desktop.Documents(Desktop.Target,false,full);
        foreach(var d in pages){
            string v=Desktop.Value(d);
            if(!v.StartsWith(Desktop.Profile) && Desktop.CleanUrl(v)=="")Desktop.CheckPage(d);
        }
        return pages;
    }
    static readonly string countPattern=@"([0-9][0-9,.]*(?:\s*万)?\s*[+＋]?)";
    static readonly Regex DateText=new Regex(@"^(?:20\d\d年)?\d{1,2}月\d{1,2}日(?:\s+\d{1,2}:\d\d)?$");
    static readonly Regex DayText=new Regex(@"^(?:今天|昨天|前天|星期[一二三四五六日天]|周[一二三四五六日天])(?:\s+\d{1,2}:\d\d)?$");
    static readonly Regex FoldedText=new Regex(@"^(?:展开)?(?:余下|剩余|另有|还有|其余)\s*([1-9]\d?)\s*篇(?:文章)?$");
    static readonly Regex LoadingText=new Regex(@"^(?:正在加载|加载中|查看更多|加载更多|下拉加载)");
    static readonly Regex CounterTail=new Regex(@"\s+(?:阅读(?:量)?|阅读原文|点赞|赞|转发|分享)\s*[:：]?\s*(?:\d|--).*",RegexOptions.Singleline);
    static readonly Condition partsFilter=new OrCondition(Desktop.Text,Desktop.Type(ControlType.Image));
    static readonly Condition contentFilter=new OrCondition(partsFilter,Desktop.Type(ControlType.Hyperlink));
    static readonly string[] BodyIds={"js_content","js_article_content","js_text_content","js_share_content"};
    static readonly string[] AuthorIds={"js_author_name","js_author","js_article_author","js_original_author","author_name"};
    static readonly string[] HeaderIds={"meta_content","js_meta_content","js_article_meta"};
    static readonly Condition HeaderFields=new OrCondition(AuthorIds.Concat(HeaderIds).Concat(BodyIds)
        .Concat(new[]{"js_image_desc"}).Select(id=>(Condition)new PropertyCondition(AE.AutomationIdProperty,id)).ToArray());
    const string BylineRoles=@"(?:原创作者|作者|撰文|文|记者|特约记者|通讯员|编辑|责任编辑|责编|校对|摄影|整理|来源)";
    static readonly Regex BylineLabel=new Regex("^"+BylineRoles+@"(?:\s*[：:|｜/]\s*|\s+)(.+)$");
    static readonly Regex BylineLabelOnly=new Regex("^"+BylineRoles+@"\s*[：:|｜/]?$");
    static DateTime Beijing {get{return DateTime.UtcNow.AddHours(8);}}
    static void Emit(object data){Console.WriteLine(json.Serialize(data));Console.Out.Flush();}
    public static void Status(string message){Emit(new{type="status",text=message});}
    static void Issue(string text,string title,string stamp,string read,string url=""){Emit(new{type="issue",text=text,title=title,stamp=stamp,read=read,account=account,url=url});}
    static string Name(AE d){return Desktop.Label(Desktop.Id(d,"js_name","js_wx_follow_nickname"));}
    static string Title(AE d){
        string s=Desktop.Label(Desktop.Id(d,"activity-name","js_msg_title"));
        if(s=="" && Desktop.Id(d,"js_image_desc")!=null){
            var parent=Desktop.Id(d,"js_content");
            if(parent==null)return "";
            string visible=Desktop.Label(parent.FindFirst(TreeScope.Children,Desktop.Text));
            if(Same(visible,Desktop.Label(d)))s=visible;
        }
        return s;
    }
    static bool Same(string a,string b){return a!="" && Desktop.Strip(a)==Desktop.Strip(b);}
    internal static string BylineCandidate(string value,string publisher,string title,bool authorField){
        string line=(value??"").Trim();
        if(line.Length==0 || line.Length>120 || line.Contains("\n") || line.Contains("\r"))return "";
        line=Regex.Replace(line,@"^原创\s+","").Trim();
        if(line=="" || Same(line,publisher) || Same(line,title))return "";
        string probe=line;
        if(!String.IsNullOrEmpty(publisher) && line.StartsWith(publisher,StringComparison.Ordinal))
            probe=line.Substring(publisher.Length).TrimStart();
        var role=BylineLabel.Match(probe);
        if(!role.Success && (!authorField || probe!=line))return "";
        string name=(role.Success?role.Groups[1].Value:line).Trim();
        if(name=="" || Same(name,publisher) || Same(name,title) || DateText.IsMatch(name) || DayText.IsMatch(name))return "";
        if(BylineLabelOnly.IsMatch(name) ||
           Regex.IsMatch(name,@"^(?:原创|署名|关注|已关注|阅读原文|广告|修改于|发表于|未知|赞|分享|阅读|收藏)[：:]?$|^IP属地|20\d\d[年./-]|\d{1,2}:\d\d|(?:阅读量?|点赞|分享)\s*[\d：:]|https?://|[。！？!?]"))return "";
        return line;
    }
    internal static IEnumerable<string> BylineFragments(IEnumerable<string> fields,string publisher,string title,bool dedicated){
        var cells=fields.SelectMany(x=>(x??"").Split('\n','\r')).Select(x=>x.Trim()).Where(x=>x!="").Take(36).ToArray();
        for(int i=0;i<cells.Length;i++){
            string line=cells[i];
            if(BylineLabelOnly.IsMatch(line)){
                // Some clients split the label and its value into distinct
                // elements. In a generic strip require an explicit delimiter.
                bool punctuated=Regex.IsMatch(line,@"[：:|｜/]$");
                if(i+1>=cells.Length || (!dedicated && !punctuated) ||
                   BylineLabelOnly.IsMatch(cells[i+1]) || BylineLabel.IsMatch(cells[i+1]))continue;
                line+=(punctuated?"":" ")+cells[++i];
            }
            string candidate=BylineCandidate(line,publisher,title,dedicated);
            if(candidate!="")yield return candidate;
        }
    }
    static string HeaderByline(AE doc,Story story){
        // Restrict unlabelled names to dedicated author fields. The publisher
        // and other siblings in the generic metadata strip are never authors
        // just because they happen to appear beside the publication time.
        var lines=new List<string>();
        var seen=new HashSet<string>();
        try{
            foreach(AE node in doc.FindAll(Desktop.Below,HeaderFields)){
                string id=node.Current.AutomationId;
                if(BodyIds.Contains(id) || id=="js_image_desc")return String.Join("\n",lines);
                bool dedicated=AuthorIds.Contains(id);
                string direct=Desktop.Label(node);
                var fields=dedicated && direct!="" && !BylineLabelOnly.IsMatch(direct)?new[]{direct}:
                    node.FindAll(Desktop.Below,Desktop.Text).Cast<AE>().Take(36).Select(Desktop.Label).ToArray();
                if(fields.Length==0)fields=new[]{direct};
                else if(dedicated && BylineLabelOnly.IsMatch(direct) && !BylineLabelOnly.IsMatch(fields[0]))
                    fields=new[]{direct}.Concat(fields).ToArray();
                foreach(var candidate in BylineFragments(fields,story.account,story.title,dedicated))
                    if(seen.Add(Desktop.Strip(candidate)))lines.Add(candidate);
            }
        }catch(ElementNotAvailableException){}catch(InvalidOperationException){}catch(COMException){}
        // No visible boundary or the page changed. Never take a byline from
        // the comments, a recommended article or another tab.
        return "";
    }
    static bool DefinitelyExcluded(string title){
        if(opts.titleWords==null || opts.titleWords.Length==0 || title.Contains("…") || title.Contains("..."))return false;
        var full=Regex.Replace(title.Replace("\u200b","").Replace("\ufeff","").Normalize(NormalizationForm.FormKC).ToLowerInvariant(),@"\s+"," ");
        if(full.Contains("ß") || full.Contains("ẞ") || full.Contains("ς"))return false;
        Func<string,bool> includes=word=>full.Contains(word);
        return opts.allWords?!opts.titleWords.All(includes):!opts.titleWords.Any(includes);
    }
    static string V(AE d){return Desktop.Value(d);}
    static string DateLabel(string label){
        string s=label.Trim();
        var today=Beijing.Date;
        if(DateText.IsMatch(s)){
            string a=s.Split(' ')[0];
            if(!a.Contains("年"))a=today.Year+"年"+a;
            DateTime d;
            if(!DateTime.TryParseExact(a,"yyyy年M月d日",CultureInfo.InvariantCulture,DateTimeStyles.None,out d))return "";
            if(!s.Contains("年") && d>today)d=d.AddYears(-1);
            return d.ToString("yyyy-MM-dd");
        }
        if(!DayText.IsMatch(s))return "";
        if(s.StartsWith("今天"))return today.ToString("yyyy-MM-dd");
        if(s.StartsWith("昨天"))return today.AddDays(-1).ToString("yyyy-MM-dd");
        if(s.StartsWith("前天"))return today.AddDays(-2).ToString("yyyy-MM-dd");
        int dow="日一二三四五六".IndexOf(s.Split(' ')[0].Replace("天","日").Last());
        return today.AddDays(-(((int)today.DayOfWeek-dow+7)%7)).ToString("yyyy-MM-dd");
    }
    static string DateOf(AE d) {
        var node=Desktop.Id(d,"publish_time","js_publish_time");
        var text=Desktop.Label(node);
        if(Regex.IsMatch(text,@"^20\d\d[年\-./]"))return text;
        // Stop before any body text to avoid mistaking a historical date in the story for its publication time.
        var region=Desktop.Id(d,BodyIds);
        var all=d.FindAll(Desktop.Below,new OrCondition(Desktop.Text,
            new PropertyCondition(AE.AutomationIdProperty,"js_content"),
            new PropertyCondition(AE.AutomationIdProperty,"js_article_content"),
            new PropertyCondition(AE.AutomationIdProperty,"js_text_content"),
            new PropertyCondition(AE.AutomationIdProperty,"js_share_content")));
        foreach(AE el in all.Cast<AE>().Take(24)){
            if(region!=null && Automation.Compare(region,el))break;
            var s=Desktop.Label(el);
            if(DateText.IsMatch(s) || DayText.IsMatch(s)){
                string date=DateLabel(s);
                if(date!="")return date+Regex.Match(s,@" \d{1,2}:\d\d$").Value;
            }
        }
        return "";
    }
    static string Counter(string data,string prefix){
        var m=Regex.Match(data??"",@"(?:^|\s)(?:"+prefix+@")\s*[:：]?\s*"+countPattern);
        return m.Success?Desktop.Strip(m.Groups[1].Value):"";
    }
    static void Metrics(AE d,Story story){
        if(story.gallery){
            var container=Desktop.Id(d,"js_content");
            if(container!=null)foreach(AE e in container.FindAll(TreeScope.Children,Desktop.Type(ControlType.ListItem))){
                var text=Desktop.Label(e);
                var match=Regex.Match(text,@"^阅读(?:量)?\s*[:：]?\s*(\d+(?:,\d{3})*(?:\.\d+)?\s*万?\s*[+＋]?)(?:\s*[,，]|$)");
                if(match.Success){story.read=Desktop.Strip(match.Groups[1].Value);story.readSource="文章页";break;}
            }
        }
        foreach(var key in new[]{"js_read_area3","js_read_area","readNum3","readNum"}){
            string read=Desktop.Label(Desktop.Id(d,key));
            var m=Regex.Match(read,@"^\s*(?:阅读(?:量)?\s*[:：]?\s*)?"+countPattern+@"\s*$");
            if(!m.Success)continue;
            story.read=Desktop.Strip(m.Groups[1].Value);story.readSource="文章页";break;
        }
        foreach(AE e in d.FindAll(Desktop.Below,Desktop.Button)){
            string name=Desktop.Label(e);
            var m=Regex.Match(name,@"^(点赞|赞|分享|转发|收藏|留言|在看)\s*[:：]?\s*"+countPattern+@"\s*$");
            if(!m.Success)continue;
            string field="";
            switch(m.Groups[1].Value){
                case "点赞":case "赞":field="like_num";break;
                case "分享":case "转发":field="share_num";break;
                case "收藏":field="collect_num";break;
                case "留言":field="comment_count";break;
                case "在看":field="old_like_num";break;
            }
            if(field!="" && !story.metrics.ContainsKey(field))story.metrics[field]=Desktop.Strip(m.Groups[2].Value);
        }
    }
    static string BodyText(AE region,int limit=-1){
        try{
            object pattern;
            if(region!=null && region.TryGetCurrentPattern(TextPattern.Pattern,out pattern))
                return ((TextPattern)pattern).DocumentRange.GetText(limit)??"";
        }catch(InvalidOperationException){}catch(COMException){}
        return "";
    }
    static bool HasBody(AE region){
        return region!=null && (Desktop.Find(region,partsFilter)!=null ||
            Desktop.Strip(BodyText(region,512).Replace("\uFFFC",""))!="");
    }
    internal static bool TextLink(string value){
        string plain=(value??"").Trim();
        return plain!="" && plain.Length<=400 && !Regex.IsMatch(plain,@"^(?:[a-z][a-z0-9.+-]*:|www\.|//)",RegexOptions.IgnoreCase);
    }
    static void Body(AE region,Story item) {
        if(region==null)return;
        var cache=new CacheRequest();
        cache.Add(AE.ControlTypeProperty);cache.Add(AE.NameProperty);cache.Add(AE.BoundingRectangleProperty);
        List<AE> elements;
        using(cache.Activate())elements=region.FindAll(Desktop.Below,contentFilter).Cast<AE>().ToList();
        var images=elements.Where(e=>e.Cached.ControlType==ControlType.Image).ToList();
        item.images=images.Count;
        var media=opts.images?PublicMedia.Sources(Desktop.Target,item.url,images.Count):new List<string>();
        if(opts.images && media.Count>0 && media.Any(x=>x=="")){
            // Lazy images are only requested through the reader's normal scroll action.
            int scrolled=0;
            for(int i=0;i<media.Count && scrolled<10;i++)if(media[i]==""){
                try{if(Desktop.Scroll(images[i])){scrolled++;Thread.Sleep(260);}}catch(InvalidOperationException){}
            }
            if(scrolled>0){
                Thread.Sleep(750);
                var second=PublicMedia.Sources(Desktop.Target,item.url,images.Count);
                if(second.Count==media.Count)for(int i=0;i<media.Count;i++)if(media[i]=="")media[i]=second[i];
            }
        }
        int photo=0;
        var textParts=new List<Paragraph>();
        var previous=System.Windows.Rect.Empty;
        string last="";
        foreach(var e in elements){
            bool link=e.Cached.ControlType==ControlType.Hyperlink;
            if(link){
                // A link with a text child is already represented in document
                // order. Preserve only otherwise missing display labels. Never
                // read the target URL or follow this link in client mode.
                if(!TextLink(e.Cached.Name))continue;
                try{if(Desktop.Find(e,contentFilter)!=null)continue;}
                catch(ElementNotAvailableException){continue;}catch(COMException){continue;}
            }
            if(link || e.Cached.ControlType==ControlType.Text){
                var original=e.Cached.Name??"";
                var t=original.Trim();
                var box=e.Cached.BoundingRectangle;
                if(t==""){previous=System.Windows.Rect.Empty;continue;}
                // A link or emphasized fragment may split a single displayed line.
                // Never join across a line break or a picture.
                double line=Math.Min(previous.Height,box.Height);
                if(!previous.IsEmpty && !box.IsEmpty && line>0 && box.Width>0 &&
                   Math.Abs(previous.Top-box.Top)<line*0.32 && box.Left>=previous.Right-line*0.18 &&
                   box.Left-previous.Right<line*0.95 && !last.EndsWith("\n") && !original.StartsWith("\n")){
                    string space=(last.TrimEnd()!=last || original.TrimStart()!=original)?" ":"";
                    textParts[textParts.Count-1].value+=space+t;
                }else textParts.Add(new Paragraph("text",t));
                previous=box;last=original;
            }else{
                previous=System.Windows.Rect.Empty;
                string src=photo<media.Count?media[photo]:"";
                textParts.Add(new Paragraph("image",src));
                if(src=="")item.missing++;
                photo++;
            }
        }
        item.parts=Reflow(textParts,BodyText(region),item);
    }
    static IEnumerable<Paragraph> BodyLines(Paragraph part){
        if(part.value=="")yield break;
        if(part.kind!="text" || !(part.value.Contains("\n") || part.value.Contains("\r"))){
            yield return part;
            yield break;
        }
        foreach(string line in part.value.Split('\r','\n'))
            if(Desktop.Strip(line)!="")yield return new Paragraph("text",line.Trim());
    }
    // The child controls and TextPattern come from the exact same body region.
    // Accept additional text only if every observed child character is a prefix
    // of this body. A contradictory text stream is not spliced into the story.
    internal static List<Paragraph> Reflow(List<Paragraph> source,string raw,Story story=null){
        raw=raw??"";
        var fallback=source.SelectMany(BodyLines).ToList();
        string text=Desktop.Strip(String.Concat(source.Where(x=>x.kind=="text").Select(x=>x.value)));
        string visible=Desktop.Strip(raw.Replace("\uFFFC",""));
        if(visible=="")return fallback;
        if(!visible.StartsWith(text,StringComparison.Ordinal)){
            if(story!=null)story.bodyNote="正文片段与页面文字不一致，已保留原片段，请核对原文。";
            return fallback;
        }
        bool supplemented=visible.Length>text.Length;
        if(supplemented && story!=null)story.bodyNote="已从同一正文区域补记文字。";
        var result=new List<Paragraph>();
        Action<string> add=chunk=>{
            foreach(string line in chunk.Split('\r','\n')){
                if(Desktop.Strip(line)!="")result.Add(new Paragraph("text",line.Trim()));
            }
        };
        if(supplemented){
            var images=source.Where(x=>x.kind=="image").ToList();
            var segments=raw.Split('\uFFFC');
            bool aligned=segments.Length==images.Count+1;
            if(aligned && images.Count>0){
                int observed=0,stream=0,i=0;
                foreach(var part in source){
                    if(part.kind=="text")observed+=Desktop.Strip(part.value).Length;
                    if(part.kind!="image")continue;
                    stream+=Desktop.Strip(segments[i++]).Length;
                    if(Math.Min(stream,text.Length)!=observed){aligned=false;break;}
                }
            }
            if(aligned){
                for(int i=0;i<segments.Length;i++){
                    add(segments[i]);
                    if(i<images.Count && images[i].value!="")result.Add(images[i]);
                }
                return result;
            }
            if(story!=null && images.Any(x=>x.value!=""))
                story.bodyNote="已从同一正文区域补记文字，配图位置待核对。";
        }
        raw=raw.Replace("\uFFFC","\n");
        if(text==""){
            add(raw);
            result.AddRange(fallback);
            return result;
        }
        int from=0,position=0;
        foreach(var part in source){
            if(part.kind=="text"){
                int length=Desktop.Strip(part.value).Length;
                while(length>0 && position<raw.Length){
                    char c=raw[position++];
                    if(!Char.IsWhiteSpace(c) && c!='\u200b' && c!='\ufeff' && c!='\u2060')length--;
                }
                if(length>0)return fallback;
            }else{
                add(raw.Substring(from,position-from));
                if(part.value!="")result.Add(part);
                from=position;
            }
        }
        add(raw.Substring(from));
        if(supplemented)return result;
        // Equal characters can have different line boundaries in the two UIA
        // views. Keep explicit credit lines visible to the downstream parser.
        string publisher=story==null?"":story.account;
        Func<Paragraph,bool> credit=p=>p.kind=="text" && BylineCandidate(p.value,publisher,"",false)!="";
        int originalCredits=fallback.Count(credit),reflowCredits=result.Count(credit);
        if(originalCredits!=reflowCredits)return originalCredits>reflowCredits?fallback:result;
        return result.Count>fallback.Count?fallback:result;
    }
    static void Gallery(AE d,AE desc,Story story){
        story.gallery=true;
        var article=Desktop.Id(d,"js_article");
        if(article!=null){
            foreach(AE node in article.FindAll(TreeScope.Children,Condition.TrueCondition)){
                if(node.Current.AutomationId=="js_content")break;
                if(node.Current.ControlType==ControlType.Image)story.images++;
            }
        }
        var urls=opts.images?PublicMedia.Sources(Desktop.Target,story.url,story.images,true):new List<string>();
        foreach(string url in urls)if(url!="")story.parts.Add(new Paragraph("image",url));
        story.missing=story.images-story.parts.Count;
        var pending=new StringBuilder();
        foreach(AE el in desc.FindAll(Desktop.Below,new OrCondition(Desktop.Text,Desktop.Type(ControlType.Hyperlink)))){
            if(el.Current.ControlType==ControlType.Hyperlink && Desktop.Find(el,Desktop.Text)!=null)continue;
            string value=Desktop.Label(el);
            if(Desktop.Strip(value)==""){
                if(pending.Length>0){story.parts.Add(new Paragraph("text",pending.ToString()));pending.Clear();}
            }else pending.Append(value);
        }
        if(pending.Length>0)story.parts.Add(new Paragraph("text",pending.ToString()));
    }
    static Story Article(Card expected,string seedUrl="",HashSet<string> previous=null,Dictionary<string,AE> originalTabs=null) {
        string mismatch="";
        string confirmed="",publisher="",heading="";
        bool sawArticle=false,sawTitle=false,refreshed=false;
        int redraws=0;
        Dictionary<string,AE> redrawnTabs=null;
        var elapsed=Stopwatch.StartNew();
        AE d=Desktop.Wait(()=>{
            bool full=!refreshed && elapsed.ElapsedMilliseconds>=5400;
            if(full){
                Guard();
                refreshed=true;
                Status("正在重新核对微信页面，等待正文加载");
                Desktop.Access(Desktop.Target,true);
            }
            var pages=Pages(full);
            foreach(var page in pages.AsEnumerable().Reverse()){
                var clean=Desktop.CleanUrl(V(page));
                if(clean=="" || (seedUrl!="" && clean!=seedUrl))continue;
                if(previous!=null && previous.Contains(Desktop.PageKey(page)))continue;
                sawArticle=true;
                Desktop.CheckPage(page);
                string key=Desktop.AccountKey(clean);
                string user=Name(page),title=Title(page);
                if(title=="" || user=="")continue;
                if(account!="" && (!Same(user,account) || (accountKey!="" && key!="" && key!=accountKey))){
                    mismatch="公众号已切换，为避免混入其他账号的内容，任务已停止。";continue;
                }
                if(expected!=null && !Same(title,expected.title)){
                    mismatch="文章标题与历史列表不符，未把其他页面的内容记入这篇文章。";continue;
                }
                mismatch="";
                sawTitle=true;
                var region=Desktop.Id(page,BodyIds);
                if(region==null)continue;
                if(HasBody(region) || Desktop.Id(page,"js_image_desc")!=null){
                    confirmed=clean;publisher=user;heading=title;
                    return page;
                }
            }
            // Old documents can outlive navigation. The article can also have an
            // address before its public text becomes accessible. First run every
            // visible verification check above. Restore only our new tab's view.
            if(keeper!=null && originalTabs!=null && originalTabs.Count>0 && mismatch=="" &&
               ShouldRestore(redraws,elapsed.ElapsedMilliseconds,sawTitle)){
                var tabs=QuietAction.Tabs();
                if(tabs.Count==originalTabs.Count+1 && originalTabs.Keys.All(tabs.ContainsKey)){
                    if(redrawnTabs!=null && !redrawnTabs.Keys.All(tabs.ContainsKey))
                        throw new Notice("新标签已经变化，已停止。");
                    redrawnTabs=tabs;
                    redraws++;
                    Status(sawArticle?"正文尚未加载完整，正在后台恢复阅读区":"新标签尚未显示文章，正在后台恢复阅读区");
                    keeper.RefreshView();
                    if(!SameTabs(tabs))throw new Notice("恢复阅读区时标签发生变化，已停止。");
                }
            }
            return null;
        },22000,460);
        if(d==null){
            if(mismatch!="")throw new Notice(mismatch);
            if(!sawArticle)throw new NoBody("等待超时，微信未显示新的文章页。",true);
            if(!sawTitle)throw new NoBody("已打开链接，但未能确认文章标题和公众号。");
            throw new NoBody("已核对标题和公众号，但微信未显示可读取的正文。");
        }
        Thread.Sleep(800);
        // A long page can rebuild its accessibility tree during loading. Never
        // re-click a card after navigation. Rebind only this same public URL,
        // author and heading. Any verification page still stops the reader.
        for(int attempt=0;;attempt++){
            Guard();
            try{
                var captured=Capture(d,expected);
                if(captured.url!=confirmed || !Same(captured.account,publisher) || !Same(captured.title,heading))
                    throw new Notice("阅读页已切换，已丢弃不匹配的内容。");
                return captured;
            }catch(ElementNotAvailableException){
                if(attempt>=2)throw new Notice("同一篇正文多次刷新，已停止。可从当前页继续上次任务。");
            }
            Status("正文正在刷新，正在核对原文链接");
            Thread.Sleep(1050);
            Desktop.Access(Desktop.Target,true);
            d=Desktop.Wait(()=>Pages().FirstOrDefault(a=>Desktop.CleanUrl(V(a))==confirmed &&
                Same(Name(a),publisher) && Same(Title(a),heading) && Desktop.Id(a,BodyIds)!=null),4300,380);
            if(d==null)throw new Notice("正文刷新后无法确认原文链接，已停止。");
        }
    }
    internal static bool ShouldRestore(int completed,long ms,bool title){
        if(completed==0)return ms>=(title?7200:2900);
        return completed==1 && ms>=11900;
    }
    static Story Capture(AE d,Card expected){
        Guard();
        var item=new Story{title=Title(d),account=Name(d),url=Desktop.CleanUrl(V(d)),published=DateOf(d)};
        if(item.title==""||item.account==""||item.url=="" || (account!="" && !Same(item.account,account))
           || (expected!=null && !Same(item.title,expected.title)))throw new Notice("文章窗口已变动，未保存不匹配的页面。");
        var keyNow=Desktop.AccountKey(item.url);
        if(accountKey!="" && keyNow!="" && keyNow!=accountKey)throw new Notice("文章所属公众号与请求不一致。");
        if(accountKey=="" && keyNow!="")accountKey=keyNow;
        if(account=="")account=item.account;
        if(expected!=null && DateLabelFromArticle(item)!="" && DateLabelFromArticle(item)!=expected.stamp)
            throw new Notice("正文发布日期与历史列表不符，已跳过该条。");
        item.bylineRaw=HeaderByline(d,item);
        var desc=Desktop.Id(d,"js_image_desc");
        if(desc!=null)Gallery(d,desc,item);
        else Body(Desktop.Id(d,BodyIds),item);
        Metrics(d,item);
        item.measured=Beijing.ToString("yyyy-MM-dd HH:mm:ss");
        if(expected!=null && item.published=="" && Same(item.title,expected.title) && Same(item.account,account)){
            item.published=expected.stamp;item.listDate=true;
        }
        if(expected!=null && item.published!="" && DateLabelFromArticle(item)==expected.stamp){
            if(item.read=="" && expected.read!=""){item.read=expected.read;item.readSource="公众号列表";}
            if(expected.like!="" && !item.metrics.ContainsKey("like_num"))item.metrics["like_num"]=expected.like;
        }
        if(!IsArticle(item))throw new Notice("文章在读取期间切换了，已丢弃该页。");
        return item;
    }
    static bool IsArticle(Story item){
        bool refreshed=false;
        return Desktop.Wait(()=>{
            var current=Pages().FirstOrDefault(d=>Desktop.CleanUrl(V(d))==item.url &&
                Same(Title(d),item.title) && Same(Name(d),item.account));
            if(current==null && !refreshed){
                refreshed=true;
                Desktop.Access(Desktop.Target,true);
            }
            return current;
        },4600,300)!=null;
    }
    static string DateLabelFromArticle(Story item){
        var m=Regex.Match(item.published,@"^(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})");
        return !m.Success?"":m.Groups[1].Value+"-"+m.Groups[2].Value.PadLeft(2,'0')+"-"+m.Groups[3].Value.PadLeft(2,'0');
    }
    static bool IsProfile(AE d){return d!=null && V(d).StartsWith(Desktop.Profile) && Same(Desktop.Label(d),account);}
    static AE Profile(){
        var pages=Pages();
        if(pages.Count==0 && keeper!=null){
            Desktop.Access(Desktop.Target,true);
            Desktop.Wait(()=>{pages=Pages();return pages.FirstOrDefault();},3600,280);
        }
        AE d=pages.FirstOrDefault(IsProfile);
        if(d==null){
            d=pages.LastOrDefault(a=>Desktop.CleanUrl(V(a))!="" && Same(Name(a),account));
            if(d==null)throw new Notice("当前窗口已离开目标公众号，下载已停止。");
            if(!OpenPublic(d,Desktop.Id(d,"js_name","js_wx_follow_nickname")))throw new Notice("无法在当前阅读页打开该公众号。可从微信的公众号主页启动。");
            Thread.Sleep(950);
            d=Desktop.Wait(()=>Pages().FirstOrDefault(IsProfile),12800,450);
        }
        if(d==null)throw new Notice("等待公众号主页超时，已保留成功保存的文章。");
        var app=Desktop.Wait(()=>Desktop.Id(d,"app"),5200);
        if(app==null)throw new Notice("公众号主页还未显示历史列表。");
        var tabs=Desktop.Find(app,Desktop.Type(ControlType.Tab));
        var tab=Desktop.Find(tabs??app,new AndCondition(Desktop.Name("文章"),new OrCondition(Desktop.Type(ControlType.Hyperlink),Desktop.Type(ControlType.TabItem))));
        if(tabs!=null && Desktop.Find(tabs,Desktop.Name("贴图"))!=null){
            hasPhotos=true;
            if(tab==null)throw new Notice("当前公众号没有可核对日期的“文章”栏目。贴图可用“微信单篇”读取。");
        }
        if(tab!=null){
            object p;
            bool selectable=tab.TryGetCurrentPattern(SelectionItemPattern.Pattern,out p);
            if(!selectable || !((SelectionItemPattern)p).Current.IsSelected){
                if(keeper==null && selectable)((SelectionItemPattern)p).Select();
                else if(!OpenPublic(d,tab))throw new Notice("未能切换到公众号“文章”栏目，已停止。");
                Thread.Sleep(900);
            }
            if(tab.TryGetCurrentPattern(SelectionItemPattern.Pattern,out p) && !((SelectionItemPattern)p).Current.IsSelected)
                throw new Notice("未能切换到公众号“文章”栏目，为防止混入其他内容已停止。");
        }
        return d;
    }
    // The native article list normally appends a few siblings before its loading
    // marker. Only query the new nodes. If the view was rebuilt, do a fresh scan.
    static List<AE> Appended(AE app,Catalog previous,CacheRequest cache){
        if(previous==null || previous.tail==null || previous.more==null)return null;
        try{
            var walker=Desktop.walker;
            var cursor=previous.tail;
            if(Desktop.Label(cursor)!=previous.lastLabel || !Automation.Compare(walker.GetParent(cursor),app))return null;
            var result=new List<AE>();
            for(int n=0;n<160;n++){
                cursor=walker.GetNextSibling(cursor,cache);
                if(cursor==null)return result.Count>0?result:null;
                result.Add(cursor);
                if(cursor.Cached.ControlType==ControlType.Text && LoadingText.IsMatch((cursor.Cached.Name??"").Trim()))return result;
            }
        }catch(ElementNotAvailableException){}catch(InvalidOperationException){}catch(COMException){}
        return null;
    }
    static List<AE> AllCards(AE app,CacheRequest cache){
        try{
            using(cache.Activate())
                return app.FindAll(TreeScope.Children,Condition.TrueCondition).Cast<AE>().ToList();
        }catch(COMException){
            // Very long lists can exceed the provider's single-response size.
            // Walk this very same app's direct, accessible children in order.
            Guard();
            Status("正在逐段复核长列表");
            var all=new List<AE>();
            var it=Desktop.walker;
            var elapsed=Stopwatch.StartNew();
            for(var node=it.GetFirstChild(app,cache);node!=null;node=it.GetNextSibling(node,cache)){
                if(all.Count%128==0)Guard();
                if(elapsed.ElapsedMilliseconds>10000){
                    Status("正在逐段复核长列表，已核对 "+all.Count+" 项");
                    elapsed.Restart();
                }
                all.Add(node);
                if(node.Cached.ControlType==ControlType.Text &&
                   LoadingText.IsMatch((node.Cached.Name??"").Trim()))break;
            }
            return all;
        }
    }
    static Catalog Scan(AE document,Catalog previous=null){
        Guard();
        if(!IsProfile(document))throw new Notice("公众号主页已切换，未继续操作。");
        var app=Desktop.Id(document,"app");
        var result=new Catalog();
        if(app==null)return result;
        string stamp="";
        bool pinned=false;
        // Cache the metadata for the complete visible group in one UIA request.
        // Hundreds of historical cards otherwise cost thousands of cross-process reads.
        var cache=new CacheRequest();
        cache.Add(AE.ControlTypeProperty);
        cache.Add(AE.NameProperty);
        cache.Add(AE.IsInvokePatternAvailableProperty);
        var nodes=Appended(app,previous,cache);
        if(nodes==null){
            nodes=AllCards(app,cache);
        }else{
            result.incremental=true;
            result.tail=previous.tail;result.lastLabel=previous.lastLabel;result.processed=previous.processed;
            stamp=result.edge=previous.edge;
            result.ordinals=new Dictionary<string,int>(previous.ordinals);
        }
        int remaining=nodes.Count;
        foreach(AE node in nodes){
            int fromEnd=remaining--;
            ControlType type=node.Cached.ControlType;
            string text=(node.Cached.Name??"").Trim();
            // Some builds insert an empty overlay *after* the loading marker.
            // It must never become the anchor for appended history cards.
            if(type==ControlType.Text && LoadingText.IsMatch(text)){result.more=node;break;}
            if(++result.processed%256==0)Guard();
            result.tail=node;result.lastLabel=text;
            if(type==ControlType.Text){
                if(text.Contains("置顶")){pinned=true;continue;}
                if(Regex.IsMatch(text,@"^(?:贴图|视频号|直播|短视频|合集)$")){stamp="";continue;}
                if(Regex.IsMatch(text,"^(?:已无更多|没有更多|已全部加载|已经到底|没有发布过|暂无文章|暂无内容|已显示全部|暂未发表)")){result.end=true;continue;}
                if(Regex.IsMatch(text,"操作频繁|访问频繁|请完成验证|登录已过期|请重新登录|请求过于频繁"))
                    throw new Limit("微信要求验证或暂停访问，任务已停止。");
                string date=DateLabel(text);
                if(date!=""){
                    if(stamp!=date)result.ordinals.Clear();
                    pinned=false;stamp=date;result.edge=date;
                    if(stopBefore!="" && String.CompareOrdinal(stamp,stopBefore)<0){result.older=true;break;}
                }
                continue;
            }
            if(pinned || stamp=="" || (type!=ControlType.Button && type!=ControlType.Group && type!=ControlType.Hyperlink))continue;
            if(stopAfter!="" && String.CompareOrdinal(stamp,stopAfter)>0)continue;
            var fold=FoldedText.Match(text);
            if(fold.Success){
                result.folded.Add(new KeyValuePair<AE,int>(node,fromEnd));
                result.unresolved+=Int32.Parse(fold.Groups[1].Value);
                continue;
            }
            if(Regex.IsMatch(text,@"^收起(?:\s*\d+\s*篇)?$"))continue;
            string title="",stats=text;
            if(type==ControlType.Group || text==""){
                var lines=node.FindAll(Desktop.Below,Desktop.Text).Cast<AE>().Select(Desktop.Label).Where(n=>n!="").ToList();
                if(lines.Count==0)continue;
                title=lines.FirstOrDefault(x=>!Regex.IsMatch(x,@"^(?:阅读|分享|赞|留言|转发|在看)\s*\d") && x!="原创" && x!="置顶")??"";
                stats=String.Join(" ",lines);
            }else{
                var counter=CounterTail.Match(text);
                title=counter.Success?text.Substring(0,counter.Index).Trim():text;
                stats=counter.Success?text.Substring(counter.Index).Trim():"";
            }
            if(title=="" || Regex.IsMatch(title,@"^(?:私信|关注|已关注|更多操作|搜索|加载更多|查看全部|查看头像|发消息|全部|视频|文章|服务|直播|合集|置顶|赞|分享|转发|阅读|留言)$"))continue;
            if(!Object.Equals(node.GetCachedPropertyValue(AE.IsInvokePatternAvailableProperty),true))continue;
            string baseKey=stamp+"\n"+Desktop.Strip(title);
            int index;
            result.ordinals.TryGetValue(baseKey,out index);result.ordinals[baseKey]=index+1;
            result.items.Add(new Card{title=title,stamp=stamp,token=baseKey+"\n"+index,element=node,caption=text,fromEnd=fromEnd,
                                     read=Counter(stats,"阅读量|阅读"),like=Counter(stats,"点赞|赞")});
        }
        return result;
    }
    static Catalog Page(AE d){
        Catalog result=null;
        var t=Stopwatch.StartNew();
        while(t.ElapsedMilliseconds<7000){
            result=Scan(d);
            if(result.end || result.older || result.more!=null && result.edge!="")return result;
            // When a profile is first mounted the marker can be rendered one
            // update later than the cards. Give it time to settle, without a
            // second scroll or a click on an unrecognized control.
            if(result.items.Count>0 && t.ElapsedMilliseconds>2400)return result;
            Thread.Sleep(430);
        }
        return result??new Catalog();
    }
    static Catalog More(AE d,Catalog current,Dictionary<string,AE> originalTabs=null){
        for(int attempt=0;;attempt++){
            try{return Advance(d,current,originalTabs);}
            catch(COMException ex){
                Guard();
                if(attempt>=1)throw new Notice("微信列表暂时没有响应，已保留已读取的结果。窗口状态 "+ex.ErrorCode.ToString("X8"));
            }catch(ElementNotAvailableException){
                Guard();
                if(attempt>=1)throw new Notice("微信列表已刷新，无法继续核对位置。");
            }
            Status("正在重新核对同一公众号的列表位置");
            Thread.Sleep(1800);
            Guard();
            Desktop.Access(Desktop.Target,true);
            Thread.Sleep(480);
            if(!IsProfile(d))throw new Notice("公众号主页已变动，未继续翻页。");
            var checkedPage=Scan(d);
            if(checkedPage.end || checkedPage.older || checkedPage.Cursor!=current.Cursor)return checkedPage;
            current=checkedPage;
        }
    }
    static Catalog Advance(AE d,Catalog current,Dictionary<string,AE> originalTabs){
        Guard();
        if(current.more==null)return current;
        try{if(!Desktop.Scroll(current.more))return current;}
        catch(ElementNotAvailableException){return Scan(d);}
        Thread.Sleep(1420);
        var t=Stopwatch.StartNew();
        Catalog next=current;
        int nudges=0;
        bool refreshed=false;
        // Large profiles can take several seconds to render after a normal
        // scroll. A still-present loading label is not an end-of-history marker.
        // Wait on that same page without sending any extra clicks.
        int waitMs=PageWait(current.processed);
        long updateAfter=20000;
        do{
            next=Scan(d,current);
            if(next.older || next.end || next.more!=null && next.Cursor!=current.Cursor)return next;
            if(next.more==null && t.ElapsedMilliseconds>=9000)break;
            if(!refreshed && t.ElapsedMilliseconds>=7200 && keeper!=null && originalTabs!=null &&
                next.more!=null && current.Cursor==next.Cursor){
                refreshed=true;
                CheckListWindow(d,originalTabs);
                Status("列表仍未更新，正在后台刷新原公众号的阅读区");
                keeper.RefreshView();
                CheckListWindow(d,originalTabs);
                Thread.Sleep(900);
                continue;
            }
            if(t.ElapsedMilliseconds>updateAfter){
                Status("微信仍在加载，正在等待当前页　"+current.edge);
                updateAfter=t.ElapsedMilliseconds+20000;
            }
            if(next.more!=null && next.more.Current.IsOffscreen && nudges<2){
                Guard();
                nudges++;
                if(Desktop.Scroll(next.more)){Thread.Sleep(1320);continue;}
            }
            Thread.Sleep(t.ElapsedMilliseconds>9000?1650:720);
        }while(t.ElapsedMilliseconds<waitMs);
        Guard();
        Status("等待当前页加载，正在复核日期边界");
        Thread.Sleep(1400);
        // A transient loss of the loading marker must not be reported as the
        // end of history. Re-read the same list once, without forcing a load.
        return Scan(d);
    }
    internal static int PageWait(int cells){
        return 10000+2*Math.Max(2000,Math.Min(28000,cells));
    }
    static Catalog Expand(AE d,Catalog snapshot,bool recheck=true){
        if(snapshot.folded.Count==0)return snapshot;
        int expected=snapshot.items.Count+snapshot.unresolved;
        var tabs=keeper!=null?QuietAction.Tabs():null;
        int processed=0;
        foreach(var control in snapshot.folded){
            var node=control.Key;
            Guard();
            Status("正在展开多篇推送　"+(++processed)+" / "+snapshot.folded.Count);
            try{
                if(!IsProfile(d) || !FoldedText.IsMatch(Desktop.Label(node)) ||
                   !Automation.Compare(Desktop.walker.GetParent(node),Desktop.Id(d,"app")))continue;
                if(tabs!=null && !tabs.Keys.OrderBy(v=>v).SequenceEqual(QuietAction.Tabs().Keys.OrderBy(v=>v)))
                    throw new Notice("阅读窗口标签已改变，已停止展开推送。");
                if(!OpenPublic(d,node,control.Value))continue;
                Thread.Sleep(1120);
            }catch(ElementNotAvailableException){continue;}
        }
        Guard();
        if(!IsProfile(d) || !(keeper!=null && QuietAction.IsAttachedProfile(d)) &&
           !Pages().Any(x=>IsProfile(x) && Automation.Compare(x,d)))
            throw new Notice("主页在展开时已变化，未继续操作。");
        if(tabs!=null && !tabs.Keys.OrderBy(v=>v).SequenceEqual(QuietAction.Tabs().Keys.OrderBy(v=>v)))
            throw new Notice("阅读窗口标签已改变，已停止展开推送。");
        var final=Scan(d);
        // Reload only the folded controls which still exist. Expanding earlier
        // groups can invalidate later siblings even when their titles are the
        // same. Never reuse one of the previous controls on this second pass.
        if(recheck && final.unresolved>0 && final.folded.Count>0){
            Guard();
            Status("正在复核仍未展开的 "+final.folded.Count+" 组推送");
            Thread.Sleep(1650);
            final=Expand(d,final,false);
        }
        if(final.unresolved>0 || final.items.Count<expected)
            final.warning="部分多篇推送未能核全，至少 "+Math.Max(final.unresolved,expected-final.items.Count)+" 篇待核对";
        return final;
    }
    static void ListRecords(List<Card> cards,int start,bool draft,string edge,bool queue=false){
        string measured=Beijing.ToString("yyyy-MM-dd HH:mm:ss");
        for(int n=start;n<cards.Count;n+=128){
            Guard();
            var records=cards.Skip(n).Take(128).Select(k=>new{k.title,k.stamp,k.read,k.like,k.token}).ToArray();
            Emit(new{type=queue?"queue":draft?"draft_list":"listing",account=account,items=records,measured=measured,edge=edge});
        }
    }
    static Catalog Discover(AE d){
        var tabs=keeper!=null?QuietAction.Tabs():null;
        var c=Page(d);
        // A retained profile can already hold a long list from an interrupted
        // job. Verify the pending groups in that list before scrolling further.
        if(opts.listOnly && c.items.Count>256 && c.folded.Count>0 && c.more!=null && !c.older && !c.end){
            Status("正在核对已加载的 "+c.items.Count+" 篇文章");
            c=Expand(d,c,false);
        }
        var accumulated=new List<Card>(c.items);
        var seen=new HashSet<string>(accumulated.Select(a=>a.token));
        var edges=new HashSet<string>();
        var elapsed=Stopwatch.StartNew();
        int pending=0;
        while(!c.end && !c.older && c.more!=null){
            if(opts.listOnly && accumulated.Count>pending){
                ListRecords(accumulated,pending,true,c.edge);
                pending=accumulated.Count;
            }
            string last=c.Cursor;
            if(!edges.Add(last))break;
            if(tabs!=null && edges.Count%6==1 &&
               (tabs.Count==0 || !tabs.Keys.OrderBy(v=>v).SequenceEqual(QuietAction.Tabs().Keys.OrderBy(v=>v))))
                throw new Notice("阅读窗口标签已改变，已停止翻页并保留已读内容。");
            Emit(new{type="status",stage="history",candidates=accumulated.Count,edge=c.edge,account=account,
                text="正在展开历史列表，已找到 "+accumulated.Count+" 篇候选文章"+(c.edge==""?"":"，已到 "+c.edge)});
            var next=More(d,c,tabs);
            c=next;
            foreach(var card in c.items)if(seen.Add(card.token))accumulated.Add(card);
            if(c.Cursor==last)break;
            // Recheck even when the tail of a large list seems to be moving.
            if(elapsed.ElapsedMilliseconds>110000 && c.processed<=3500){
                c=Scan(d);
                foreach(var card in c.items)if(seen.Add(card.token))accumulated.Add(card);
                elapsed.Restart();
            }
        }
        if(opts.listOnly && accumulated.Count>pending)ListRecords(accumulated,pending,true,c.edge);
        if(c.incremental)c=Scan(d);
        c=Expand(d,c);
        var full=new HashSet<string>(c.items.Select(a=>a.token));
        if(!seen.IsSubsetOf(full)){
            // Lists that recycle controls must never look like a complete range.
            c.warning="部分历史条目已离开微信列表，仅显示已核对的内容";
            foreach(var k in accumulated)if(full.Add(k.token))c.items.Add(k);
            c.items=c.items.OrderByDescending(k=>k.stamp).ToList();
        }
        return c;
    }
    static Card Locate(AE d,Card wanted){
        // A persistent profile often stays loaded alongside the open article.
        // Reuse the verified card and its exact label, including its counters.
        try{
            if(wanted.caption!="" && IsProfile(d) && wanted.element.Current.IsEnabled &&
               Desktop.Label(wanted.element)==wanted.caption && Automation.Compare(
                 Desktop.walker.GetParent(wanted.element),Desktop.Id(d,"app")))return wanted;
        }catch(ElementNotAvailableException){}catch(COMException){}
        var c=Page(d);
        while(true){
            var match=c.items.FirstOrDefault(k=>k.token==wanted.token);
            if(match!=null)return match;
            if(c.end || c.older || c.more==null)return null;
            var n=More(d,c);
            if(n.Cursor==c.Cursor)return null;
            c=n;
        }
    }
    static bool SameTabs(Dictionary<string,AE> original){
        if(original==null)return keeper==null;
        var now=QuietAction.Tabs();
        return original.Count>0 && original.Count==now.Count && original.Keys.All(now.ContainsKey);
    }
    static void CheckListWindow(AE d,Dictionary<string,AE> originalTabs){
        Guard();
        if(!SameTabs(originalTabs))throw new Notice("微信阅读窗口的标签已变动，已停止翻页。");
        if(!IsProfile(d))throw new Notice("当前页面已离开原公众号，已停止翻页。");
        // Use the same ownership check as Expand. Chromium can detach the
        // rendering surface while the same document is still in this reader.
        if(!QuietAction.IsAttachedProfile(d) &&
           !Pages().Any(x=>IsProfile(x) && Automation.Compare(x,d)))
            throw new Notice("微信暂未显示原公众号列表，已停止翻页。");
    }
    static bool OriginalList(AE profile,Dictionary<string,AE> baseline,HashSet<string> previous){
        Guard();
        if(!SameTabs(baseline))return false;
        var pages=Pages();
        return pages.Any(p=>IsProfile(p) && Automation.Compare(p,profile)) &&
            previous.SetEquals(pages.Select(Desktop.PageKey));
    }
    // A missing body alone is not proof of tab ownership. Before closing anything
    // require one added tab, one new public document, the expected account, title,
    // and a matching date if it is shown. Never close any pre-existing tab.
    static string MissingArticle(Card wanted,HashSet<string> previous){
        var added=Pages().Where(p=>!previous.Contains(Desktop.PageKey(p))).ToList();
        if(added.Count!=1)return "";
        var page=added[0];
        var clean=Desktop.CleanUrl(V(page));
        if(clean=="")return "";
        Desktop.CheckPage(page,true);
        string key=Desktop.AccountKey(clean);
        if(!Same(Name(page),account) || !Same(Title(page),wanted.title) ||
           (accountKey!="" && key!="" && key!=accountKey))return "";
        string date=DateLabelFromArticle(new Story{published=DateOf(page)});
        return date!="" && date!=wanted.stamp?"":clean;
    }
    static string ReviewGap(AE profile,Card wanted,Dictionary<string,AE> baseline,HashSet<string> previous){
        Guard();
        string url="";
        if(!OriginalList(profile,baseline,previous)){
            if(keeper==null || baseline==null || baseline.Count==0)
                throw new Notice("未能确认原公众号列表，已停止。");
            var current=QuietAction.Tabs();
            if(current.Count!=baseline.Count+1 || !baseline.Keys.All(current.ContainsKey))
                throw new Notice("阅读窗口状态已改变，未关闭任何标签，已停止。");
            url=MissingArticle(wanted,previous);
            if(url=="")throw new Notice("无法核对新标签中的文章，已保留该标签并停止。");
            if(!QuietAction.CloseAdded(baseline,()=>MissingArticle(wanted,previous)==url &&
                SameTabs(current),Guard))
                throw new Notice("无法确认当前文章标签已关闭，已停止。");
            Thread.Sleep(780);
            if(!OriginalList(profile,baseline,previous))throw new Notice("未能返回原公众号列表，已停止。");
        }
        Thread.Sleep(700);
        if(!OriginalList(profile,baseline,previous))throw new Notice("核对时原公众号或标签发生变化，已停止。");
        return url;
    }
    static bool RetryEntry(AE profile,Card wanted,Dictionary<string,AE> baseline,HashSet<string> previous){
        if(keeper!=null)keeper.WaitForPause(Guard);
        var entry=Locate(profile,wanted);
        if(entry==null || !OriginalList(profile,baseline,previous))return false;
        // Use the verified label and bounds instead of the optional ordinal hint.
        return OpenPublic(profile,entry.element,0);
    }
    internal static string GapAction(bool noNavigation,bool ownedPage,bool retried,int stalled){
        if(ownedPage || !noNavigation)return "skip";
        if(!retried)return "retry";
        return stalled>=2?"stop":"skip";
    }
    internal static List<Card> SelectTargets(List<Card> all,string[] targets){
        if(targets==null)return all;
        var selected=new HashSet<string>(targets,StringComparer.Ordinal);
        var counts=all.GroupBy(c=>c.stamp+"\n"+Desktop.Strip(c.title))
                      .ToDictionary(g=>g.Key,g=>g.Count());
        // A date/title ordinal alone cannot prove that two identically named
        // cards haven't traded places. Leave ambiguous cases for review.
        return all.Where(c=>selected.Contains(c.token) &&
            counts[c.stamp+"\n"+Desktop.Strip(c.title)]==1).ToList();
    }
    static void Run(){
        account="";accountKey="";
        stopBefore=opts.start??"";stopAfter=opts.end??"";
        Desktop.Background=opts.background;
        bool active=String.IsNullOrWhiteSpace(opts.url);
        Status(active?"正在识别微信中的公开文章或公众号主页":"正在通过微信全局搜索打开文章链接");
        AE doc=active?Desktop.Current(new IntPtr(opts.selectedWindow),opts.expectedAccount,opts.whole):Desktop.Open(opts.url);
        if(doc==null)throw new Notice(active?"没有找到已打开的微信公开文章或公众号主页。":"微信没有打开该文章。请检查链接和网络。");
        Guard();
        string initialAddress=Desktop.CleanUrl(V(doc));
        string initialPublisher=initialAddress==""?Desktop.Label(doc):"";
        Desktop.Quiet();
        doc=Desktop.Wait(()=>Pages().FirstOrDefault(a=>initialAddress!=""?Desktop.CleanUrl(V(a))==initialAddress:
            V(a).StartsWith(Desktop.Profile) && Same(Desktop.Label(a),initialPublisher)),6000);
        if(doc==null)throw new Notice("微信阅读窗口未能显示目标文章。请打开文章后再试。");
        string startingUrl=Desktop.CleanUrl(V(doc));
        string startingAccount=startingUrl==""?Desktop.Label(doc):Name(doc);
        if(!String.IsNullOrWhiteSpace(opts.expectedAccount) && startingAccount!="" && !Same(startingAccount,opts.expectedAccount))
            throw new Notice("公开页面的公众号与指定名称不符，已停止。");
        if(opts.background && opts.whole){
            if(startingUrl!=""){
                Status("等待微信加载首篇正文和公众号名称");
                doc=Desktop.Wait(()=>{
                    foreach(var x in Pages()){
                        if(Desktop.CleanUrl(V(x))!=startingUrl)continue;
                        Desktop.CheckPage(x);
                        var region=Desktop.Id(x,BodyIds);
                        if(Name(x)!="" && HasBody(region))return x;
                    }
                    return null;
                },18200,500);
                if(doc==null)throw new Notice("首篇正文未加载。请在微信打开目标文章，待显示正文后选择“使用微信当前页”。");
                startingAccount=Name(doc);
            }
            if(String.IsNullOrWhiteSpace(startingAccount) || (!String.IsNullOrWhiteSpace(opts.expectedAccount) && !Same(startingAccount,opts.expectedAccount)))
                throw new Notice("未能确认目标公众号，后台任务没有开始。");
            var tabs=QuietAction.Tabs();
            if(tabs.Count==0)throw new Notice("未找到可核对的微信标签栏，已停止后台操作。请用独立的微信阅读窗口重试。");
            if(!active && !Desktop.NewReader && tabs.Count>1)
                throw new Notice("微信已打开文章。若允许临时收起它所在的阅读窗口，请选中该文章，勾选“使用微信当前页”再开始。已有标签会保留。");
            Status("正在将微信文章放入独立的后台窗口");
            keeper=ReadingWindow.Start(doc,opts.client);
            Desktop.Parked=true;
            Emit(new{type="readerReady",helper=keeper.GuardId});
            Status("后台阅读已启动，可以继续使用微信主窗口和其他软件");
            doc=Desktop.Wait(()=>Pages().FirstOrDefault(a=>startingUrl!=""?
                Desktop.CleanUrl(V(a))==startingUrl:V(a).StartsWith(Desktop.Profile) && Same(Desktop.Label(a),startingAccount)),7200);
            if(doc==null)throw new Notice("微信未在后台保留目标页面，已停止。");
        }
        Story seed=null;
        if(V(doc).StartsWith(Desktop.Profile)){
            account=Desktop.Label(doc);
            if(!opts.whole)throw new Notice("当前是公众号主页，请使用“整个公众号”下载。");
        }else if((opts.listOnly || opts.targets!=null) && opts.whole){
            account=Name(doc);
            accountKey=Desktop.AccountKey(startingUrl);
        }else{
            try{seed=Article(null,startingUrl);account=seed.account;}
            catch(Notice){
                if(!opts.whole || Name(doc)=="" || Desktop.CleanUrl(V(doc))=="")throw;
                account=Name(doc);accountKey=Desktop.AccountKey(Desktop.CleanUrl(V(doc)));
            }
            if(!opts.whole){
                Emit(new{type="plan",account=account,total=1,boundary="指定文章",complete=true});
                Emit(seed);
                Emit(new{type="done",complete=true,boundary="指定文章"});
                return;
            }
        }
        if(account=="")throw new Notice("无法确认目标公众号名称。");
        if(opts.targets!=null){
            if(!opts.whole || opts.listOnly || String.IsNullOrWhiteSpace(opts.expectedAccount) ||
               !Same(account,opts.expectedAccount))throw new Notice("恢复任务的公众号与原记录不符，已停止。");
            if(!String.IsNullOrEmpty(opts.expectedPublisher)){
                if(accountKey!="" && opts.expectedPublisher!=accountKey)
                    throw new Notice("文章所属公众号与任务记录不一致，未继续读取。");
                accountKey=opts.expectedPublisher;
            }
        }
        if(!String.IsNullOrWhiteSpace(opts.expectedAccount) && !Same(account,opts.expectedAccount))
            throw new Notice("目标公众号已经变动，下载已停止。");
        Status("正在读取「"+account+"」的历史文章");
        AE profile;
        Catalog index;
        try{
            profile=Profile();
            // Resolve the first page only after the reader has applied the
            // account change, background size and monitor scaling.
            if(keeper!=null)Thread.Sleep(1770);
            index=Discover(profile);
        }
        catch(Notice){if(seed!=null && !opts.listOnly)Emit(seed);throw;}
        bool complete=(index.older || index.end) && index.warning=="" && index.unresolved==0;
        string edge=index.older?"已翻到 "+index.edge+"，早于起始日":index.end?"已到达历史列表底部":
           index.edge==""?"未能识别完整历史列表":"可见列表到 "+index.edge+"，尚未确认底部";
        if(hasPhotos)edge="公开文章栏目，不含单独贴图。"+edge;
        if(index.warning!="")edge+="。"+index.warning;
        if(opts.listOnly)edge+="。仅读取公众号列表，未逐篇核对链接";
        if(opts.targets!=null){
            index.items=SelectTargets(index.items,opts.targets);
            if(index.items.Count!=opts.targets.Length){
                complete=false;
                edge+="。有 "+(opts.targets.Length-index.items.Count)+" 个原条目已变动、重名或暂未找到，保留待处理状态";
            }
        }
        Emit(new{type="plan",account=account,publisher=accountKey,total=index.items.Count,boundary=edge,complete=complete});
        if(index.items.Count==0 && !complete && opts.targets==null){
            if(seed!=null)Emit(seed);
            throw new Notice("历史列表暂不可读。已尝试保留入口文章，未把列表当作空公众号。");
        }
        if(opts.listOnly){
            ListRecords(index.items,0,false,index.edge);
            EndReading();
            Emit(new{type="done",complete=complete,boundary=edge});
            return;
        }
        // A profile alone has no public article identifier. Verify it using
        // one new article before consulting the saved copies. A title is
        // only a hint for ordering, never sufficient proof of account identity.
        var keep=new HashSet<string>(opts.retained??new string[0]);
        if(keep.Count>0 && accountKey==""){
            var possible=new HashSet<string>(keep.Where(k=>k.Contains("\n")).Select(k=>k.Substring(k.IndexOf('\n')+1)));
            var candidate=index.items.FindIndex(k=>!DefinitelyExcluded(k.title) &&
                !possible.Contains(account+"\n"+k.stamp+"\n"+Desktop.Strip(k.title)));
            if(candidate>0){
                var first=index.items[candidate];
                index.items.RemoveAt(candidate);
                index.items.Insert(0,first);
            }
        }
        ListRecords(index.items,0,false,index.edge,true);
        int i=0;
        var visited=new HashSet<string>();
        var unique=index.items.GroupBy(k=>k.stamp+"\n"+Desktop.Strip(k.title)).ToDictionary(k=>k.Key,k=>k.Count());
        bool needProfile=false;
        int stalled=0;
        Dictionary<string,AE> baseline=keeper==null?null:QuietAction.Tabs();
        foreach(var wanted in index.items){
            Guard();
            i++;
            Emit(new{type="progress",position=i,total=index.items.Count,title=wanted.title,account=account});
            if(DefinitelyExcluded(wanted.title)){
                Emit(new{type="skipped",title=wanted.title,text="标题未命中"});
                continue;
            }
            string lookup=wanted.stamp+"\n"+Desktop.Strip(wanted.title);
            if(keep.Count>0 && accountKey!="" && unique[lookup]==1 && keep.Contains(accountKey+"\n"+account+"\n"+lookup)){
                Emit(new{type="retained",title=wanted.title,stamp=wanted.stamp,account=account,publisher=accountKey});
                continue;
            }
            bool seedMatch=seed!=null && Same(seed.title,wanted.title) && DateLabelFromArticle(seed)==wanted.stamp && unique[lookup]==1;
            if(seedMatch){
                if(seed.read=="" && wanted.read!=""){seed.read=wanted.read;seed.readSource="公众号列表";}
                visited.Add(seed.url);Emit(seed);continue;
            }
            if(needProfile){Thread.Sleep(680);profile=Profile();needProfile=false;}
            Thread.Sleep(750);
            if(keeper!=null)keeper.WaitForPause(Guard);
            var entry=Locate(profile,wanted);
            if(entry==null){Issue("未能重新定位该篇文章",wanted.title,wanted.stamp,wanted.read);continue;}
            if(keeper!=null)keeper.WaitForPause(Guard);
            Guard();
            if(!SameTabs(baseline))throw new Notice("专窗的标签发生变化，已停止，其他标签没有被关闭。");
            var previous=new HashSet<string>(Pages().Select(Desktop.PageKey));
            if(!IsProfile(profile) || !OpenPublic(profile,entry.element,entry.fromEnd)){
                if(keeper!=null)throw new Notice("无法核对后台文章按钮，已停止以免打开其他内容。");
                Issue("文章入口不可用",wanted.title,wanted.stamp,wanted.read);
                continue;
            }
            needProfile=true;
            Thread.Sleep(1180);
            Story article=null;
            for(int attempt=0;;attempt++){
                try{
                    article=Article(wanted,"",previous,baseline);
                    stalled=0;
                    if(visited.Add(article.url))Emit(article);
                    else Issue("重复链接，已去重",wanted.title,wanted.stamp,wanted.read);
                    break;
                }catch(NoBody ex){
                    string url;
                    try{url=ReviewGap(profile,wanted,baseline,previous);}
                    catch(Notice why){throw new Notice(ex.Message+" "+why.Message);}
                    string action=GapAction(ex.noNavigation,url!="",attempt>0,stalled);
                    if(action=="retry"){
                        Status("仍在原公众号列表，正在重新定位一次《"+wanted.title+"》");
                        if(!RetryEntry(profile,wanted,baseline,previous))
                            throw new Notice("无法再次确认文章入口，已停止。");
                        Thread.Sleep(1180);
                        continue;
                    }
                    if(action=="stop")throw new Notice("连续 3 篇在重试后仍未打开，已停止，请检查微信阅读窗口。");
                    stalled=ex.noNavigation && url==""?stalled+1:0;
                    if(url!="" && visited.Contains(url))Issue("重复链接，已去重",wanted.title,wanted.stamp,wanted.read);
                    else Issue((attempt>0?"重试后仍未打开该文。":ex.Message)+" 已确认返回原列表，继续下一篇。",
                        wanted.title,wanted.stamp,wanted.read,url);
                    break;
                }
            }
            if(keeper!=null && article!=null){
                Guard();
                var now=QuietAction.Tabs();
                if(now.Count==baseline.Count && baseline.Keys.All(now.ContainsKey))continue;
                if(!QuietAction.CloseAdded(baseline,()=>IsArticle(article),Guard))
                    throw new Notice("未能确认新标签已正确关闭，已保留文章并停止，避免标签累积。");
            }
        }
        EndReading();
        Emit(new{type="done",complete=complete,boundary=edge});
    }
    static void EndReading(){
        if(keeper==null)return;
        var job=keeper;keeper=null;
        job.Dispose();Desktop.Parked=false;
        Emit(new{type="background",returned=job.Returned,failed=job.Failed});
        if(job.Interrupted)throw new Notice(job.Problem);
    }
    static int Failed(string message,bool limit=false){
        // Settle the window first, even when page identification failed. The
        // parent can then report any focus hand-offs before it sees the error.
        try{EndReading();}
        catch(Notice ex){if(!message.Contains(ex.Message))message+=" "+ex.Message;}
        Emit(new{type="error",text=message,limit=limit});
        return limit?3:2;
    }
    [STAThread]static int Main(string[] args){
        Console.InputEncoding=new UTF8Encoding(false);Console.OutputEncoding=new UTF8Encoding(false);
        Desktop.Init();
        if(args.Length==1 && args[0]=="--watch-reader")return ReadingWindow.Watch();
        try{
            opts=json.Deserialize<Options>(Console.ReadLine());
            if(opts==null)throw new Notice("未收到下载条件。");
            var cancelReader=new Thread(()=>{try{string line=Console.ReadLine();if(line==null || line=="stop")cancelled=true;}catch(System.IO.IOException){cancelled=true;}});
            cancelReader.IsBackground=true;cancelReader.Start();
            Run();return 0;
        }catch(OperationCanceledException){return 4;}
        catch(WindowProtection ex){return Failed(ex.Message);}
        catch(Limit ex){return Failed(ex.Message,true);}
        catch(Notice ex){return Failed(ex.Message);}
        catch(ElementNotAvailableException){return Failed("微信页面发生变化，已安全停止。请重试。");}
        catch(Exception ex){return Failed("微信窗口暂时无法读取，已保留结果。诊断类型 "+ex.GetType().Name);}
        finally{if(keeper!=null)keeper.Dispose();Desktop.Parked=false;}
    }
}
