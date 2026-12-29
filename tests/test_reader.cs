// Offline checks. These do not attach to the user's WeChat client.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;

internal class TestReader {
    const BindingFlags Flags=BindingFlags.Static|BindingFlags.NonPublic;
    static int count;
    static void Equal(string actual,string expected){
        count++;
        if(actual!=expected)throw new Exception("Check "+count+" expected <"+expected+">, got <"+actual+">");
    }
    static string Call(string name,params object[] args){
        return (string)typeof(Reader).GetMethod(name,Flags).Invoke(null,args);
    }
    static string Pieces(List<Paragraph> input,string raw){
        return String.Join("|",Reader.Reflow(input,raw).Select(p=>p.kind+"="+p.value));
    }
    static string Credit(string value,bool authorField=false){
        return Reader.BylineCandidate(value,"示例新闻","测试文章",authorField);
    }
    [STAThread] public static void Main(){
        try{RunChecks();}
        catch(Exception ex){
            Console.WriteLine("Failed after "+count+" checks.");
            for(;ex!=null;ex=ex.InnerException)Console.WriteLine(ex.GetType().Name+" "+ex.Message);
            Environment.ExitCode=1;
        }
    }
    static void RunChecks(){
        var retryCards=new List<Card>{
            new Card{token="a",stamp="2026-12-28",title="成功"},
            new Card{token="b",stamp="2026-12-28",title="失败"},
            new Card{token="c",stamp="2026-12-28",title="重名"},
            new Card{token="d",stamp="2026-12-28",title="重 名"},
            new Card{token="e",stamp="2026-12-27",title="重名"}};
        Equal(Reader.SelectTargets(retryCards,null).Count.ToString(),"5");
        Equal(Reader.SelectTargets(retryCards,new string[0]).Count.ToString(),"0");
        Equal(Reader.SelectTargets(retryCards,new[]{"b","b","c","missing"}).Single().token,"b");
        Equal(Reader.SelectTargets(retryCards,new[]{"c","d"}).Count.ToString(),"0");
        Equal(Reader.SelectTargets(retryCards,new[]{"e"}).Single().token,"e");
        Equal(Reader.TextLink("此前报道标题").ToString(),"True");
        Equal(Reader.TextLink("https://mp.weixin.qq.com/s/example").ToString(),"False");
        Equal(Reader.TextLink("//example.org").ToString(),"False");
        Equal(Reader.TextLink("  ").ToString(),"False");
        string url="https://mp.weixin.qq.com/s?__biz=YWJj&mid=123&idx=2&sn=ABC";
        Equal(Desktop.CleanUrl(url+"&extra=unwanted#tag"),url);
        Equal(Desktop.AccountKey(url),"YWJj");
        Equal(Desktop.CleanUrl("http://mp.weixin.qq.com/s/demo_article?id=1"),"https://mp.weixin.qq.com/s/demo_article");
        Equal(Desktop.CleanUrl("https://mp.weixin.qq.com.invalid/s/abc"),"");
        Equal(Desktop.CleanUrl("https://wrong@mp.weixin.qq.com/s/abc"),"");
        Equal(Desktop.CleanUrl("https://mp.weixin.qq.com:8080/s/abc"),"");
        Equal(Desktop.CleanUrl("https://mp.weixin.qq.com/mp/profile_ext"),"");
        Equal(Desktop.CleanUrl(url+"&mid=456"),"");
        Equal(Desktop.DocumentKey("doc42",url)==Desktop.DocumentKey("doc42",url)?"old":"new","old");
        Equal(Desktop.DocumentKey("doc42",url)==Desktop.DocumentKey("doc42",url.Replace("idx=2","idx=3"))?"old":"new","new");
        Equal(Reader.GapAction(true,false,false,0),"retry");
        Equal(Reader.GapAction(true,false,true,0),"skip");
        Equal(Reader.GapAction(true,false,true,2),"stop");
        Equal(Reader.GapAction(true,true,false,2),"skip");
        Equal(Reader.GapAction(false,false,false,2),"skip");
        Equal(Reader.ShouldRestore(0,1800,false).ToString(),"False");
        Equal(Reader.ShouldRestore(0,3000,false).ToString(),"True");
        Equal(Reader.ShouldRestore(0,3000,true).ToString(),"False");
        Equal(Reader.ShouldRestore(0,7300,true).ToString(),"True");
        Equal(Reader.ShouldRestore(1,11900,false).ToString(),"True");
        Equal(Reader.ShouldRestore(2,21000,false).ToString(),"False");
        Equal(ReadingWindow.Busy(1000,900).ToString(),"True");
        Equal(ReadingWindow.Busy(1550,900).ToString(),"False");
        Equal(ReadingWindow.Busy(100,UInt32.MaxValue-200).ToString(),"True");
        CheckTransfers();
        Equal(typeof(NoBody).IsAssignableFrom(typeof(Limit)).ToString(),"False");
        Equal(Call("Counter","阅读 10万+ 赞 30","阅读量|阅读"),"10万+");
        Equal(Call("Counter","阅读\u2006203 赞\u200610万+","阅读量|阅读"),"203");
        Equal(Call("Counter","赞 10万+ 在看 1万","阅读量|阅读"),"");
        Equal(Call("Counter","阅读量： 3.2 万 赞 8","阅读量|阅读"),"3.2万");
        var today=DateTime.UtcNow.AddHours(8).Date;
        Equal(Call("DateLabel","今天 20:05"),today.ToString("yyyy-MM-dd"));
        Equal(Call("DateLabel","昨天"),today.AddDays(-1).ToString("yyyy-MM-dd"));
        Equal(Call("DateLabel","前天"),today.AddDays(-2).ToString("yyyy-MM-dd"));
        Equal(Call("DateLabel","2024年2月29日 18:00"),"2024-02-29");
        Equal(Call("DateLabel","2025年2月29日"),"");
        Equal(Call("DateLabel","3月12日办活动"),"");
        Equal(Reader.PageWait(15).ToString(),"14000");
        Equal(Reader.PageWait(9500).ToString(),"29000");
        Equal(Reader.PageWait(120000).ToString(),"66000");
        var fold=(Regex)typeof(Reader).GetField("FoldedText",Flags).GetValue(null);
        Equal(fold.Match("余下 1 篇").Groups[1].Value,"1");
        Equal(fold.Match("还有 3 篇文章").Groups[1].Value,"3");
        Equal(fold.Match("余下 1 篇论文 阅读 123").Groups[1].Value,"");
        var nodes=new List<Paragraph>{new Paragraph("text","测试"),new Paragraph("text","标题"),
            new Paragraph("image","x"),new Paragraph("text","段落")};
        Equal(Pieces(nodes,"测试标题\r\n\uFFFC段落"),"text=测试标题|image=x|text=段落");
        Equal(Pieces(nodes,"无关内容"),"text=测试|text=标题|image=x|text=段落");
        nodes[2].value="";
        Equal(Pieces(nodes,"测试标题 段落"),"text=测试标题|text=段落");
        Equal(Pieces(new List<Paragraph>(),"第一句\r\n第二句"),"text=第一句|text=第二句");
        Equal(Credit("林青"),"");
        Equal(Credit("林青",true),"林青");
        Equal(Credit("原创  林青",true),"林青");
        Equal(Credit("原创",true),"");
        Equal(Credit("示例新闻",true),"");
        Equal(Credit("作者：示例新闻"),"");
        Equal(Credit("作者： 测试文章"),"");
        Equal(Credit("作者： 林青"),"作者： 林青");
        Equal(Credit("示例新闻记者 张一 李二"),"示例新闻记者 张一 李二");
        Equal(Credit("责任编辑｜杨柳"),"责任编辑｜杨柳");
        Equal(Credit("记者在现场采访"),"");
        Equal(Credit("阅读 10万+",true),"");
        Equal(Credit("IP属地 上海",true),"");
        Equal(Credit("2026年12月28日 15:00",true),"");
        Equal(Credit("2026年12月28日 15:00"),"");
        Equal(Credit("作者：",true),"");
        Equal(Credit("通讯员",true),"");
        Equal(String.Join("\n",Reader.BylineFragments(new[]{"原创","作者：","林青","示例新闻","责任编辑：周乙\n校对 张三","上海"},"示例新闻","测试文章",false)),
            "作者：林青\n责任编辑：周乙\n校对 张三");
        Equal(String.Join("\n",Reader.BylineFragments(new[]{"记者","蓝天"},"示例新闻","测试文章",true)),"记者 蓝天");
        Equal(String.Join("\n",Reader.BylineFragments(new[]{"记者","上海","编辑：","示例新闻","作者：","2026年12月1日","记者："},"示例新闻","测试文章",false)),"");
        Equal(String.Join("\n",Reader.BylineFragments(new[]{"作者：","记者：林青"},"示例新闻","测试文章",false)),"记者：林青");
        var pictureOnly=new List<Paragraph>{new Paragraph("image","img")};
        Equal(Pieces(pictureOnly,"标题下正文\uFFFC责任编辑：杨柳"),"text=标题下正文|image=img|text=责任编辑：杨柳");
        Equal(Pieces(pictureOnly,"正文\r\n编辑：林青"),"text=正文|text=编辑：林青|image=img");
        Equal(Pieces(pictureOnly,"\uFFFC"),"image=img");
        var prefix=new List<Paragraph>{new Paragraph("text","第一段"),new Paragraph("image","img")};
        Equal(Pieces(prefix,"第一段\n\uFFFC正文末尾\n记者 张一"),"text=第一段|image=img|text=正文末尾|text=记者 张一");
        Equal(Pieces(prefix,"第一段\n补记"),"text=第一段|image=img|text=补记");
        Equal(Pieces(prefix,"第一段"),"text=第一段|image=img");
        Equal(Pieces(prefix,"第一段\uFFFC"),"text=第一段|image=img");
        Equal(Pieces(prefix,"第一段\n补记\uFFFC"),"text=第一段|text=补记|image=img");
        Equal(Pieces(prefix,"\uFFFC第一段\n补记"),"text=第一段|image=img|text=补记");
        var hints=new Story();
        Reader.Reflow(prefix,"第一段\n补记",hints);
        Equal(hints.bodyNote.Contains("配图位置待核对").ToString(),"True");
        hints=new Story();
        Reader.Reflow(prefix,"第一段\uFFFC补记",hints);
        Equal(hints.bodyNote.Contains("补记文字").ToString(),"True");
        hints=new Story();
        Reader.Reflow(prefix,"别篇内容",hints);
        Equal(hints.bodyNote.Contains("不一致").ToString(),"True");
        hints=new Story();
        Reader.Reflow(prefix,"第一段",hints);
        Equal(hints.bodyNote,"");
        Equal(Pieces(new List<Paragraph>{new Paragraph("text","正文\n署名")},"正文\n署名"),"text=正文|text=署名");
        var signed=new List<Paragraph>{new Paragraph("text","正文"),new Paragraph("text","编辑：林青")};
        Equal(Pieces(signed,"正文编辑：林青"),"text=正文|text=编辑：林青");
        Equal(Pieces(new List<Paragraph>{new Paragraph("text","正文编辑：林青")},"正文\n编辑：林青"),"text=正文|text=编辑：林青");
        Equal(Pieces(new List<Paragraph>{new Paragraph("text","正文\n编辑：林青")},""),"text=正文|text=编辑：林青");
        Equal(Pieces(new List<Paragraph>{new Paragraph("text","正文折行")},"正文\n折行"),"text=正文折行");
        var missing=new List<Paragraph>{new Paragraph("image",""),new Paragraph("image","img2")};
        Equal(Pieces(missing,"头\uFFFC中\uFFFC尾"),"text=头|text=中|image=img2|text=尾");
        Equal(Pieces(missing,"\uFFFC\uFFFC"),"image=img2");
        Console.WriteLine("Reader offline checks: "+count+" passed.");
    }

    // No real HWNDs. These are the same samples used by the placement helper.
    static void CheckTransfers(){
        var wait=new SurfaceTransfer(true);
        Func<int,bool,bool,bool,string> step=(ms,mini,active,ready)=>
            wait.Observe(ms,true,mini,active,ready).ToString();
        Equal(step(0,false,true,false),"Wait");
        Equal(step(155,false,true,false),"Minimize");
        Equal(step(250,false,true,false),"Wait");
        Equal(step(655,false,true,false),"Wait");
        Equal(step(800,true,false,true),"Wait");
        Equal(step(925,true,false,true),"Restore");
        wait=new SurfaceTransfer(true);
        Equal(step(0,false,true,false),"Wait");
        Equal(step(63,false,false,true),"Wait");
        Equal(step(200,false,false,true),"Continue");
        wait=new SurfaceTransfer(true);
        Equal(step(0,false,true,false),"Wait");
        Equal(step(200,false,false,false),"Wait");
        Equal(step(1300,false,true,false),"Stop");
        Equal(wait.Stage.ToString(),"52");
        wait=new SurfaceTransfer(true);
        Equal(step(0,true,false,false),"Wait");
        Equal(step(1300,true,false,false),"Stop");
        Equal(wait.Stage.ToString(),"53");
        wait=new SurfaceTransfer(true);
        Equal(wait.Observe(180,false,false,true,false).ToString(),"Stop");
        Equal(wait.Stage.ToString(),"51");
        wait=new SurfaceTransfer(false);
        Equal(step(0,false,false,true),"Wait");
        Equal(step(150,false,false,true),"Wait");
        Equal(step(155,true,false,true),"Wait");
        Equal(step(320,true,false,true),"Wait");
        Equal(step(650,true,false,true),"Restore");
        Equal(ReadingWindow.AfterRestore(60,0,false,true,false).ToString(),"Wait");
        Equal(ReadingWindow.AfterRestore(760,130,false,true,true).ToString(),"Continue");
        Equal(ReadingWindow.AfterRestore(760,0,false,false,true).ToString(),"Stop");
        Equal(ReadingWindow.AfterRestore(1180,0,false,true,false).ToString(),"Stop");
        Equal(ReadingWindow.AfterRestore(200,105,true,true,true).ToString(),"Continue");
        Equal(ReadingWindow.ProtectionMessage(52).Contains("未能收起").ToString(),"True");
        Equal(ReadingWindow.ProtectionMessage(55).Contains("55").ToString(),"True");
        Equal(ReadingWindow.ProtectionMessage(52).Contains("验证").ToString(),"False");
        var status=ReadingWindow.ParseReport("focus 4 1 260 True 52","restore_error");
        Equal(status.Reason.ToString(),"52");
        Equal(status.Returned.ToString(),"4");
        Equal(status.Failed.ToString(),"1");
        Equal(status.RestoreFailed.ToString(),"True");
        status=ReadingWindow.ParseReport("focus 0 0 0 False 55","");
        Equal(status.Interrupted.ToString(),"True");
        Equal(status.Reason.ToString(),"55");
        status=ReadingWindow.ParseReport("refreshed","focus 2 0 76 False 0");
        Equal(status.Interrupted.ToString(),"False");
        Equal(status.Returned.ToString(),"2");
    }
}
