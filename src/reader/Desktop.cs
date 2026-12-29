using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web;
using System.Windows.Automation;
using AE=System.Windows.Automation.AutomationElement;

// This bridge uses the normal Windows search box and the public reader only.
// It has no networking, no keyboard input and no knowledge of WeChat's storage.
internal class Notice:Exception {public Notice(string message):base(message){}}
// Only a missing public body may be handled as an individual article failure.
// Verification, mismatching documents, and changes to the reader remain fatal.
internal sealed class NoBody:Notice {
    public readonly bool noNavigation;
    public NoBody(string message,bool noNavigation=false):base(message){this.noNavigation=noNavigation;}
}
internal sealed class Limit:Exception {public Limit(string message):base(message){}}

internal static class Desktop {
    public const string Search="weixin://resourceid/Search/";
    public const string Profile="weixin://resourceid/SubscriptionProfile/";
    public static readonly TreeScope Below=TreeScope.Descendants;
    public static readonly Condition Text=Type(ControlType.Text), Button=Type(ControlType.Button), Document=Type(ControlType.Document);
    static readonly HashSet<IntPtr> requested=new HashSet<IntPtr>();
    public static readonly TreeWalker walker=TreeWalker.ControlViewWalker;
    public static volatile bool Background;
    public static IntPtr Target;
    public static bool NewReader;
    public static bool Parked;
    static readonly Stopwatch blank=Stopwatch.StartNew();
    static bool recoverAttempted;
    static int lastDocument;
    [StructLayout(LayoutKind.Sequential)] struct Point { public int X;public int Y; }
    delegate bool Callback(IntPtr h,IntPtr state);
    [DllImport("user32.dll")]static extern bool EnumWindows(Callback proc,IntPtr state);
    [DllImport("user32.dll")]static extern bool EnumChildWindows(IntPtr h,Callback proc,IntPtr state);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)]static extern int GetClassName(IntPtr h,StringBuilder name,int max);
    [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32.dll")]static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")]static extern bool ShowWindowAsync(IntPtr h,int command);
    [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]static extern bool SetCursorPos(int x,int y);
    [DllImport("user32.dll")]static extern bool GetCursorPos(out Point point);
    [DllImport("user32.dll")]static extern bool ScreenToClient(IntPtr h,ref Point point);
    [DllImport("user32.dll")]static extern void mouse_event(uint flags,uint x,uint y,uint data,UIntPtr extra);
    [DllImport("user32.dll")]static extern IntPtr SendMessageTimeout(IntPtr h,uint m,IntPtr w,IntPtr l,uint flags,uint timeout,out IntPtr result);
    [DllImport("user32.dll")]static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")]static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")]static extern bool SetWindowPos(IntPtr h,IntPtr behind,int x,int y,int cx,int cy,uint flags);
    public static void Init(){try{SetProcessDpiAwarenessContext(new IntPtr(-4));}catch{SetProcessDPIAware();}}
    public static string CleanUrl(string input) {
        Uri url;
        if(!Uri.TryCreate(input,UriKind.Absolute,out url) || url.Host!="mp.weixin.qq.com" ||
           (url.Scheme!="https" && url.Scheme!="http") || !url.IsDefaultPort || url.UserInfo.Length!=0)return "";
        if(Regex.IsMatch(url.AbsolutePath,@"^/s/[\w-]+/?$"))return "https://mp.weixin.qq.com"+url.AbsolutePath.TrimEnd('/');
        if(url.AbsolutePath!="/s")return "";
        var p=HttpUtility.ParseQueryString(url.Query);
        if(!Regex.IsMatch(p["__biz"]??"",@"^[A-Za-z0-9_=/+\-]{1,120}$") ||
           !Regex.IsMatch(p["mid"]??"", @"^\d{1,30}$") || !Regex.IsMatch(p["idx"]??"", @"^\d{1,30}$"))return "";
        var pairs=new List<string>();
        foreach(var k in new[]{"__biz","mid","idx","sn"}){
            if(k=="sn" && !Regex.IsMatch(p[k]??"", @"^[a-zA-Z0-9_-]{1,96}$"))continue;
            pairs.Add(k+"="+Uri.EscapeDataString(p[k]));
        }
        return "https://mp.weixin.qq.com/s?"+String.Join("&",pairs);
    }
    public static string AccountKey(string address){
        Uri uri;
        return Uri.TryCreate(address,UriKind.Absolute,out uri)?HttpUtility.ParseQueryString(uri.Query)["__biz"]??"":"";
    }
    public static string Strip(string text){return Regex.Replace(text??"",@"[\s\u200b\ufeff\u2060]","");}
    public static string Class(IntPtr h){var s=new StringBuilder(128);GetClassName(h,s,s.Capacity);return s.ToString();}
    static bool Owned(IntPtr h,string name){
        try{int pid;GetWindowThreadProcessId(h,out pid);using(var p=Process.GetProcessById(pid)){return p.ProcessName==name;}}catch{return false;}
    }
    public static List<IntPtr> Canvases(IntPtr parent){
        var all=new List<IntPtr>();
        EnumChildWindows(parent,(h,a)=>{if(Class(h)=="Chrome_RenderWidgetHostHWND")all.Add(h);return true;},IntPtr.Zero);
        return all;
    }
    static List<IntPtr> Windows(bool client){
        var all=new List<IntPtr>();
        if(client){
            foreach(AE element in AE.RootElement.FindAll(TreeScope.Children,Cls("mmui::MainWindow"))){
                var handle=new IntPtr(element.Current.NativeWindowHandle);
                if(Owned(handle,"Weixin"))all.Add(handle);
            }
            if(all.Count>0)return all;
        }
        EnumWindows((h,a)=>{
            try{
                if(client){
                    if(Class(h).StartsWith("Qt") && Owned(h,"Weixin") && AE.FromHandle(h).Current.ClassName=="mmui::MainWindow")all.Add(h);
                }else if(IsWindowVisible(h) && Class(h).StartsWith("Chrome_WidgetWin_") && Owned(h,"WeChatAppEx"))all.Add(h);
            }catch(ElementNotAvailableException){}
            return true;
        },IntPtr.Zero);
        return all;
    }
    public static void Access(IntPtr h,bool force=false){
        foreach(var handle in new[]{h}.Concat(Canvases(h))){
            if(!requested.Add(handle) && !force)continue;
            IntPtr ignored;
            SendMessageTimeout(handle,0x003d,IntPtr.Zero,new IntPtr(1),2,480,out ignored);
        }
    }
    public static Condition Type(ControlType ct){return new PropertyCondition(AE.ControlTypeProperty,ct);}
    public static Condition Cls(string name){return new PropertyCondition(AE.ClassNameProperty,name);}
    public static Condition Name(string name){return new PropertyCondition(AE.NameProperty,name);}
    public static AE Find(AE e,Condition cond){return e==null?null:e.FindFirst(Below,cond);}
    public static AE Id(AE e,params string[] ids){
        foreach(string id in ids){
            var node=Find(e,new PropertyCondition(AE.AutomationIdProperty,id));
            if(node!=null)return node;
        }
        return null;
    }
    public static string Label(AE e){return e==null?"":(e.Current.Name??"").Trim();}
    public static string Value(AE e){
        if(e==null)return "";
        return (e.GetCurrentPropertyValue(ValuePattern.ValueProperty,true) as string)??"";
    }
    public static bool Invoke(AE e){
        object pattern;
        if(e==null || !e.Current.IsEnabled || !e.TryGetCurrentPattern(InvokePattern.Pattern,out pattern))return false;
        ((InvokePattern)pattern).Invoke();return true;
    }
    public static bool Scroll(AE e){
        object p;
        if(e==null || !e.TryGetCurrentPattern(ScrollItemPattern.Pattern,out p))return false;
        ((ScrollItemPattern)p).ScrollIntoView();return true;
    }
    public static void CheckPage(AE doc,bool allowUnavailable=false){
        string path=Value(doc).Split('?','#')[0];
        if(!path.StartsWith("https://mp.weixin.qq.com/") && !path.StartsWith("https://weixin110.qq.com/"))return;
        if(Regex.IsMatch(path,"captcha|verify|wappoc|weixin110",RegexOptions.IgnoreCase))
            throw new Limit("微信要求验证，任务已停止。已保存的文章会保留。");
        if(Id(doc,"js_content","js_article_content","js_text_content","js_share_content")!=null)return;
        bool unavailable=false;
        foreach(AE t in doc.FindAll(Below,Text).Cast<AE>().Take(14)){
            var s=Label(t);
            if(Regex.IsMatch(s,"环境异常|安全验证|完成验证|请先验证|操作频繁|访问过于频繁|请在微信客户端打开|频繁操作|请求频繁|需要登录|暂时无法访问"))
                throw new Limit("微信要求验证或限制访问，已停止。请在官方客户端查看提示。");
            if(Regex.IsMatch(s,"内容已被删除|该内容已删除|已被作者删除|内容暂时无法查看|已停止访问|链接已过期|此内容因违规"))
                unavailable=true;
        }
        if(unavailable && !allowUnavailable)throw new NoBody("微信提示此文已失效或暂时无法查看。");
    }
    // The browser shell has only a few dozen controls. Searching through the
    // contents of all loaded tabs for *every* transition also walks tens of
    // thousands of old cards. Stop at top-level reader documents, keeping the
    // parent checks and falling back for window layouts we do not understand.
    static bool VisitShell(AE node,CacheRequest cache,List<AE> result,int depth,ref int budget){
        if(depth>24 || --budget<0)return false;
        AutomationElementCollection children;
        using(cache.Activate())children=node.FindAll(TreeScope.Children,Condition.TrueCondition);
        foreach(AE next in children){
            var kind=next.Cached.ControlType;
            if(kind==ControlType.Document){
                // Control View often flattens the native host. Check the exact
                // Raw View parent, as we do before opening any card.
                var host=TreeWalker.RawViewWalker.GetParent(next);
                if(depth==0 || host==null || host.Current.ClassName!="Chrome_RenderWidgetHostHWND")return false;
                result.Add(next);
            }else if(kind!=ControlType.Button && kind!=ControlType.Text &&
                     kind!=ControlType.Image && kind!=ControlType.TabItem){
                if(!VisitShell(next,cache,result,depth+1,ref budget))return false;
            }
        }
        return true;
    }
    static List<AE> TopPages(AE win){
        try{
            int budget=224;
            var cache=new CacheRequest();
            cache.Add(AE.ControlTypeProperty);
            var pages=new List<AE>();
            if(VisitShell(win,cache,pages,0,ref budget) && pages.Count>0)return pages;
        }catch(InvalidOperationException){}catch(ElementNotAvailableException){}catch(COMException){}
        return null;
    }
    public static List<AE> Documents(IntPtr h,bool reader=false,bool full=false) {
        if(h==IntPtr.Zero || !Owned(h,"WeChatAppEx"))return new List<AE>();
        Access(h);
        var win=AE.FromHandle(h);
        var docs=!full && (reader || (Parked && h==Target))?TopPages(win):null;
        if(docs==null)docs=win.FindAll(Below,Document).Cast<AE>().ToList();
        var doc=docs.FirstOrDefault();
        if(h==Target){
            if(doc==null && blank.ElapsedMilliseconds>2200)Access(h,true);
            if(!Background && !Parked && doc==null && blank.ElapsedMilliseconds>4800 && !recoverAttempted){
                recoverAttempted=true;
                Reader.Status("正在恢复微信的页面显示");
                ShowWindowAsync(h,7);
                Thread.Sleep(600);
                ShowWindowAsync(h,9);
                Thread.Sleep(1000);
                Access(h,true);
                Thread.Sleep(450);
                docs=win.FindAll(Below,Document).Cast<AE>().ToList();
                doc=docs.FirstOrDefault();
            }
            if(doc!=null){
                blank.Restart();recoverAttempted=false;
                int hash=String.Join(".",doc.GetRuntimeId()).GetHashCode();
                if(hash!=lastDocument){
                    lastDocument=hash;
                }
            }
        }
        return docs;
    }
    public static AE Doc(IntPtr h){
        return Documents(h).FirstOrDefault();
    }
    public static AE Wait(Func<AE> get,int ms,int pause=300){
        var timer=Stopwatch.StartNew();
        do{
            try{var e=get();if(e!=null)return e;}
            catch(ElementNotAvailableException){}
            catch(InvalidOperationException){}
            catch(COMException){}
            Thread.Sleep(pause);
        }while(timer.ElapsedMilliseconds<ms);
        return null;
    }
    public static AE Current(IntPtr selected=default(IntPtr),string expected="",bool whole=false){
        bool ambiguous=false;
        var current=Wait(()=>{
            var windows=Windows(false);
            foreach(var h in windows.OrderBy(k=>GetForegroundWindow()==k?0:IsIconic(k)?2:1)){
                if(selected!=IntPtr.Zero && selected!=h)continue;
                // A profile may be a panel above another account, or above the
                // original article. Both documents can still be "visible" to UIA.
                var docs=Documents(h,Background && selected==h).Where(a=>CleanUrl(Value(a))!="" || Value(a).StartsWith(Profile)).ToList();
                if(!String.IsNullOrWhiteSpace(expected))
                    docs=docs.Where(a=>Strip(expected)==Strip(Value(a).StartsWith(Profile)?
                        Label(a):Label(Id(a,"js_name","js_wx_follow_nickname")))).ToList();
                if(docs.Count<1)continue;
                var doc=docs.Count==1?docs[0]:null;
                // A single public story can sit underneath its own profile.
                // In whole-account mode both specify the same target. Keep
                // the article as the seed so it supplies the public identifier.
                if(whole && docs.Count==2 && docs.Count(a=>Value(a).StartsWith(Profile))==1){
                    var story=docs.First(a=>CleanUrl(Value(a))!="");
                    var name=Strip(Label(Id(story,"js_name","js_wx_follow_nickname")));
                    var publisher=Strip(Label(docs.First(a=>Value(a).StartsWith(Profile))));
                    if(name!="" && name==publisher)doc=story;
                }
                if(doc==null){
                    var active=docs.Where(a=>a.Current.HasKeyboardFocus).ToList();
                    if(active.Count==0)active=docs.Where(a=>
                        Find(a,new PropertyCondition(AE.HasKeyboardFocusProperty,true))!=null).ToList();
                    if(active.Count==1)doc=active[0];
                    else{
                        var visible=docs.Where(a=>!a.Current.IsOffscreen).ToList();
                        if(visible.Count==1)doc=visible[0];
                        else{ambiguous=true;return null;}
                    }
                }
                if(doc!=null){Target=h;return doc;}
            }
            return null;
        },3300);
        if(current==null && ambiguous)throw new Notice("同一阅读窗口中有多个公开页面。请点一下目标文章正文或主页，再用“使用微信当前页”开始。");
        return current;
    }
    public static void Quiet() {
        if(Target==IntPtr.Zero)return;
        if(!Parked && IsIconic(Target)){
            // A minimized WeChat omits its tab strip. Restore it once at launch
            // without asking Windows for the foreground in background mode.
            ShowWindowAsync(Target,Background?4:9);Thread.Sleep(820);
            Access(Target,true);Thread.Sleep(490);
        }
        blank.Restart();
    }
    static bool OpenVerifiedRow(AE panel,AE row,ValuePattern field,string query,int pid){
        if(panel==null || row==null || field==null || row.Current.IsOffscreen || !row.Current.IsEnabled ||
           panel.Current.ClassName!="mmui::SearchContentPopover" || panel.Current.ProcessId!=pid ||
           row.Current.ClassName!="mmui::XTableCell" || row.Current.ProcessId!=pid ||
           Label(row)!=query || field.Current.Value!=query)return false;
        var h=new IntPtr(panel.Current.NativeWindowHandle);
        int id;
        if(h==IntPtr.Zero || GetWindowThreadProcessId(h,out id)==0 || id!=pid || !IsWindowVisible(h))return false;
        var r=row.Current.BoundingRectangle;
        var box=panel.Current.BoundingRectangle;
        if(r.IsEmpty || !box.Contains(r) || r.Width<15 || r.Height<10)return false;
        var pt=new Point{X=(int)(r.Left+r.Width/2),Y=(int)(r.Top+r.Height/2)};
        if(!ScreenToClient(h,ref pt) || pt.X<0 || pt.Y<0 || pt.X>box.Width || pt.Y>box.Height)return false;
        var where=new IntPtr(pt.X|(pt.Y<<16));
        IntPtr ignored;
        SendMessageTimeout(h,0x200,IntPtr.Zero,where,2,950,out ignored);
        if(Label(row)!=query || field.Current.Value!=query || !IsWindowVisible(h))return false;
        SendMessageTimeout(h,0x201,new IntPtr(1),where,2,950,out ignored);
        SendMessageTimeout(h,0x202,IntPtr.Zero,where,2,950,out ignored);
        return true;
    }
    static void ClickSearch(AE e,IntPtr focus) {
        if(e==null||e.Current.IsOffscreen||!e.Current.IsEnabled)throw new Notice("微信搜索框暂时不可用。");
        if(focus!=IntPtr.Zero){SetForegroundWindow(focus);Thread.Sleep(320);}
        var rect=e.Current.BoundingRectangle;
        if(rect.IsEmpty || rect.Width<2 || rect.Height<2)throw new Notice("未找到微信搜索区域。");
        int x=(int)(rect.Left+rect.Width/2),y=(int)(rect.Top+rect.Height/2);
        var hit=AE.FromPoint(new System.Windows.Point(x,y));
        for(int k=0;k<7 && hit!=null && !Automation.Compare(hit,e);k++)hit=walker.GetParent(hit);
        if(hit==null || !Automation.Compare(hit,e))throw new Notice("微信搜索框被其他窗口遮挡，已暂停以免误点。可用“微信当前页面”继续。");
        Point p;
        if(!GetCursorPos(out p) || !SetCursorPos(x,y))throw new Notice("当前 Windows 桌面无法交互。");
        try {
            mouse_event(2,0,0,0,UIntPtr.Zero);
            mouse_event(4,0,0,0,UIntPtr.Zero);
        }finally{SetCursorPos(p.X,p.Y);}
    }
    static IntPtr Client(){
        IntPtr h=Windows(true).FirstOrDefault();
        if(h!=IntPtr.Zero)return h;
        if(Process.GetProcessesByName("Weixin").Length==0){
            var exe=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Tencent","Weixin","Weixin.exe");
            if(!File.Exists(exe))throw new Notice("未检测到 Windows 微信 4.x。请先启动微信并正常登录，或使用“公开链接”模式。");
            Reader.Status("正在启动电脑微信。如需登录，请在微信里完成确认。");
            Process.Start(new ProcessStartInfo(exe){UseShellExecute=true});
        }else Reader.Status("等待电脑微信主窗口。若出现登录提示，需先在微信确认。");
        for(int n=0;n<50;n++){Thread.Sleep(850);h=Windows(true).FirstOrDefault();if(h!=IntPtr.Zero)return h;}
        throw new Notice("没有找到已登录的微信主窗口。请先通过微信正常登录。");
    }
    public static AE Open(string address){
        var prior=new HashSet<IntPtr>(Windows(false));
        string query=CleanUrl(address);
        if(query=="")throw new Notice("需要有效的微信公众号文章链接。");
        var h=Client();
        if(IsIconic(h) || !IsWindowVisible(h)){ShowWindowAsync(h,9);Thread.Sleep(550);}
        if(GetForegroundWindow()!=h){
            SetForegroundWindow(h);
            Thread.Sleep(350);
        }
        var root=AE.FromHandle(h);
        Func<AE> popup=()=>{
            var p=Find(root,Cls("mmui::SearchContentPopover"));
            return p!=null&&!p.Current.IsOffscreen?p:null;
        };
        var pop=popup();
        if(pop==null){
            var master=Find(root,Cls("mmui::ChatMasterView"));
            var start=Find(master,new AndCondition(Button,Name("搜索"),Cls("mmui::XButton")));
            if(start==null){
                var direct=Find(Find(master,Cls("mmui::XSearchField")),new AndCondition(
                    Type(ControlType.Edit),Cls("mmui::XValidatorTextEdit"),Name("搜索")));
                if(direct!=null && !direct.Current.IsOffscreen && direct.Current.IsEnabled)start=direct;
            }
            if(start==null)throw new Notice("未找到电脑微信的全局搜索。可先在微信打开文章，再选择“微信当前页面”。");
            if(start.Current.ControlType==ControlType.Edit){
                var input=start.GetCurrentPattern(ValuePattern.Pattern) as ValuePattern;
                if(input==null || input.Current.IsReadOnly)throw new Notice("微信全局搜索框不可用。");
                if(!String.IsNullOrWhiteSpace(input.Current.Value) && input.Current.Value!=query)
                    throw new Notice("微信正在搜索其他内容，已保留原输入。");
                start.SetFocus();
                Thread.Sleep(470);
                if(start.Current.ClassName!="mmui::XValidatorTextEdit" || Label(start)!="搜索" || start.Current.IsOffscreen || !start.Current.IsEnabled)
                    throw new Notice("微信搜索栏位置改变，未执行输入。");
                if(String.IsNullOrWhiteSpace(input.Current.Value))input.SetValue(query);
                pop=Wait(popup,3800,250);
            }else{
                try{Invoke(start);}catch(InvalidOperationException){}
                pop=Wait(popup,1100,200);
                if(pop==null){ClickSearch(start,h);pop=Wait(popup,3500);}
            }
        }
        if(pop==null)throw new Notice("微信没有打开搜索面板，未执行输入。");
        var edit=Find(Find(pop,Cls("mmui::XSearchField")),new AndCondition(Cls("mmui::XValidatorTextEdit"),Type(ControlType.Edit)));
        if(edit==null){
            var master=Find(root,Cls("mmui::ChatMasterView"));
            var box=Find(master,Cls("mmui::XSearchField"));
            edit=Find(box,new AndCondition(Cls("mmui::XValidatorTextEdit"),Type(ControlType.Edit)));
        }
        if(edit==null || edit.Current.IsOffscreen || !edit.Current.IsEnabled)throw new Notice("没有找到可用的微信全局搜索框。");
        var field=edit.GetCurrentPattern(ValuePattern.Pattern) as ValuePattern;
        if(field==null || field.Current.IsReadOnly)throw new Notice("微信全局搜索框不可用。");
        if(!String.IsNullOrWhiteSpace(field.Current.Value) && field.Current.Value!=query)
            throw new Notice("微信正在搜索其他内容，已保留原输入。请收起该搜索面板后重试。");
        if(field.Current.Value!=query)field.SetValue(query);
        Thread.Sleep(950);
        var row=Wait(()=>{
            var current=popup();
            if(current==null)return null;
            pop=current;
            var liveBox=Find(pop,Cls("mmui::XSearchField"))??
                Find(Find(root,Cls("mmui::ChatMasterView")),Cls("mmui::XSearchField"));
            var live=Find(liveBox,new AndCondition(Cls("mmui::XValidatorTextEdit"),Type(ControlType.Edit)));
            if(live==null || live.Current.IsOffscreen || live.Current.ProcessId!=root.Current.ProcessId)return null;
            var value=live.GetCurrentPattern(ValuePattern.Pattern) as ValuePattern;
            if(value==null || value.Current.Value!=query)return null;
            field=value;
            return current.FindAll(Below,Cls("mmui::XTableCell")).Cast<AE>().FirstOrDefault(a=>!a.Current.IsOffscreen && Label(a)==query);
        },6600,340);
        if(row==null || field.Current.Value!=query)throw new Notice("微信没显示与输入完全匹配的搜索项。可从微信当前文章页继续。");
        try{
            if(!OpenVerifiedRow(pop,row,field,query,root.Current.ProcessId) && !Invoke(row))
                throw new Notice("未能打开公众号链接。请使用微信当前页。");
        }catch(ElementNotAvailableException){
            // Some builds destroy the popup before Invoke returns. Check the resulting
            // public search card rather than trying to click the disappearing row again.
        }
        Thread.Sleep(1050);
        var card=Wait(()=>{
            foreach(var hwnd in Windows(false).OrderBy(k=>prior.Contains(k)?1:0)){
                var doc=Documents(hwnd).FirstOrDefault(a=>Value(a).StartsWith(Search) &&
                    Value(Find(a,Type(ControlType.Edit)))==query);
                if(doc==null)continue;
                var link=Find(doc,new AndCondition(Text,Name("访问网页")));
                if(link==null)continue;
                var group=walker.GetParent(link);
                var match=group.FindAll(TreeScope.Children,Text).Cast<AE>().Select(k=>Strip(Label(k))).Any(
                    s=>s==query || s==query.Substring(8) || s==Uri.UnescapeDataString(query.Substring(8)));
                if(match){Target=hwnd;NewReader=!prior.Contains(hwnd);return group;}
            }
            return null;
        },14500,450);
        if(card==null)throw new Notice("未找到微信的“访问网页”入口。可在微信打开该公开文章，改用“微信当前页面”。");
        var existing=new HashSet<string>(Documents(Target).Where(d=>CleanUrl(Value(d))!="").Select(PageKey));
        if(!Invoke(card))throw new Notice("微信未能打开公开链接，可用“微信当前页”继续。");
        Reader.Status("正在读取文章、署名和发布日期");
        Thread.Sleep(1000);
        return Wait(()=>{
            var docs=Documents(Target);
            foreach(var el in docs)if(CleanUrl(Value(el))=="")CheckPage(el);
            var d=docs.LastOrDefault(a=>CleanUrl(Value(a))!="" && !existing.Contains(PageKey(a)));
            if(d==null)return null;
            var url=CleanUrl(Value(d));
            if(url==""){CheckPage(d);return null;}
            if(AccountKey(query)!="" && AccountKey(url)!=""){
                var request=HttpUtility.ParseQueryString(new Uri(query).Query);
                var result=HttpUtility.ParseQueryString(new Uri(url).Query);
                if(new[]{"__biz","mid","idx"}.Any(k=>request[k]!=result[k]))
                    throw new Notice("打开的文章标识与链接不一致，已停止。");
            }else if(AccountKey(query)=="" && AccountKey(url)=="" && url!=query)
                throw new Notice("当前文章与请求的链接不一致，已停止。");
            return d;
        },16500,500);
    }
    // The WeChat reader can keep its native UIA document when it navigates.
    public static string PageKey(AE page){
        return DocumentKey(String.Join(".",page.GetRuntimeId()),CleanUrl(Value(page)));
    }
    internal static string DocumentKey(string runtime,string publicUrl){
        return runtime+"\n"+publicUrl;
    }
}
