// The owner of the temporary placement runs independently of the UIA reader.
// Closing the pipe (including an unexpected exit) always returns the original
// window to the desktop. Only the public article window can be leased.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using AE=System.Windows.Automation.AutomationElement;

// A focus hand-off and a renderer refresh have different success conditions.
// For a hand-off the user may already be working in another application, with
// the disabled reader still parked. A refresh really does need a minimize cycle.
internal enum SurfaceAction { Wait, Minimize, Restore, Continue, Stop }
internal sealed class SurfaceTransfer {
    readonly bool yielding;
    long stableSince=-1;
    bool lastMinimized,nudged;
    public int Stage=51;
    internal SurfaceTransfer(bool yielding){this.yielding=yielding;}
    internal SurfaceAction Observe(long ms,bool isolated,bool minimized,bool active,bool ready){
        if(!isolated){Stage=51;return SurfaceAction.Stop;}
        Stage=!minimized?52:!ready?53:54;
        if(ms>=1200)return SurfaceAction.Stop;
        if(active || !ready || (!minimized && !yielding))stableSince=-1;
        else if(stableSince<0 || minimized!=lastMinimized)stableSince=ms;
        lastMinimized=minimized;
        if(stableSince>=0 && ms-stableSince>=100 && (yielding || ms>=620))
            return minimized?SurfaceAction.Restore:SurfaceAction.Continue;
        // Some clients acknowledge SC_MINIMIZE without minimizing their disabled
        // window. At most once, and only if that very window STILL owns focus,
        // ask Windows to minimize it directly. Never activate another application.
        if(yielding && active && !minimized && !nudged && ms>=140){
            nudged=true;
            return SurfaceAction.Minimize;
        }
        return SurfaceAction.Wait;
    }
}

internal sealed class WindowProtection:Exception {
    public WindowProtection(string message):base(message){}
}

internal sealed class ReadingWindow:IDisposable {
    [StructLayout(LayoutKind.Sequential)]struct Rect {public int left,top,right,bottom;}
    [StructLayout(LayoutKind.Sequential)]struct LastInput {public uint size,tick;}
    [DllImport("user32.dll")]static extern bool GetLastInputInfo(ref LastInput data);
    [StructLayout(LayoutKind.Sequential)]struct Placement {
        public int length,flags,command,minX,minY,maxX,maxY;
        public Rect normal;
        public static Placement Empty(){return new Placement{length=Marshal.SizeOf(typeof(Placement))};}
    }
    [DllImport("user32.dll")]static extern bool IsWindow(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")]static extern bool EnableWindow(IntPtr h,bool enabled);
    [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")]static extern IntPtr GetAncestor(IntPtr h,uint type);
    [DllImport("user32.dll")]static extern IntPtr GetParent(IntPtr h);
    [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out int id);
    [DllImport("user32.dll")]static extern bool GetWindowPlacement(IntPtr h,ref Placement p);
    [DllImport("user32.dll")]static extern bool SetWindowPlacement(IntPtr h,ref Placement p);
    [DllImport("user32.dll")]static extern bool ShowWindow(IntPtr h,int cmd);
    [DllImport("user32.dll")]static extern bool ShowWindowAsync(IntPtr h,int cmd);
    [DllImport("user32.dll")]static extern IntPtr SendMessageTimeout(IntPtr h,uint msg,IntPtr cmd,IntPtr data,uint flags,uint timeout,out IntPtr result);
    [DllImport("user32.dll")]static extern bool SetWindowPos(IntPtr h,IntPtr z,int x,int y,int w,int height,uint flags);
    [DllImport("user32.dll")]static extern bool GetWindowRect(IntPtr h,out Rect r);
    [DllImport("user32.dll")]static extern IntPtr MonitorFromRect(ref Rect r,uint flags);
    [DllImport("user32.dll")]static extern int GetSystemMetrics(int code);
    [DllImport("user32.dll")]static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll",SetLastError=true)]static extern int GetWindowLong(IntPtr h,int n);
    [DllImport("user32.dll",SetLastError=true)]static extern int SetWindowLong(IntPtr h,int n,int flags);

    readonly IntPtr page;
    readonly int pid;
    Placement original;
    bool moved,paused,otherInFront,addedNoActivate;
    const int NoActivate=0x08000000;
    Process helper;
    public int Returned,Failed;
    public int GuardId {get{return helper.Id;}}
    public bool Interrupted;
    public int Reason;
    public bool RestoreFailed;
    string earlyReport="";
    int transition;
    ReadingWindow(IntPtr target,int process){page=target;pid=process;original=Placement.Empty();}
    // MonitorFromRect expects physical coordinates. After an accessibility call
    // the caller's thread may be using a different window's DPI context. Reset
    // this helper's own thread before comparing rectangles or placing a window.
    static void PhysicalPixels(){
        try{SetThreadDpiAwarenessContext(new IntPtr(-4));}catch(EntryPointNotFoundException){}
    }
    static int Right {get{return GetSystemMetrics(76)+GetSystemMetrics(78);}}
    // A monitor arrangement is not necessarily a rectangle. Chromium sometimes
    // suspends lazy loading beyond the bounding desktop, even when ScrollIntoView
    // has succeeded. Prefer unoccupied space inside that rectangle. Check the
    // real monitor rectangles, including taskbars, with room for window shadows.
    static bool Outside(Rect r,int margin){
        if(r.right<=r.left || r.bottom<=r.top)return false;
        r.left-=margin;r.right+=margin;r.top-=margin;r.bottom+=margin;
        return MonitorFromRect(ref r,0)==IntPtr.Zero;
    }
    static Rect Position(){
        int minX=GetSystemMetrics(76),minY=GetSystemMetrics(77),maxX=Right,maxY=minY+GetSystemMetrics(79);
        int[] xs={minX+80,maxX-1580,minX-750,maxX-750,(minX+maxX-1500)/2,minX-1240,maxX-260};
        int[] ys={maxY-750,minY-1250,minY+80,maxY-2080,(minY+maxY-2000)/2,maxY-260,minY-1740};
        foreach(int y in ys)foreach(int x in xs){
            var area=new Rect{left=x,top=y,right=x+1500,bottom=y+2000};
            if(x+1500>minX && y+2000>minY && x<maxX && y<maxY && Outside(area,40))return area;
        }
        return new Rect{left=maxX+240,top=minY+56,right=maxX+1740,bottom=minY+2056};
    }
    bool SameWindow(){
        int id;
        return page!=IntPtr.Zero && IsWindow(page) && GetWindowThreadProcessId(page,out id)!=0 &&
            id==pid && Desktop.Class(page).StartsWith("Chrome_WidgetWin_") &&
            GetParent(page)==IntPtr.Zero && GetAncestor(page,2)==page;
    }
    bool Offscreen(){
        PhysicalPixels();
        Rect r;
        return SameWindow() && !IsWindowEnabled(page) && GetWindowRect(page,out r) &&
            !IsIconic(page) && Outside(r,12);
    }
    bool Active(){
        var fg=GetForegroundWindow();
        return fg==page || (fg!=IntPtr.Zero && GetAncestor(fg,2)==page);
    }
    bool HandedOff(){
        var fg=GetForegroundWindow();
        return fg!=IntPtr.Zero && fg!=page && GetAncestor(fg,2)!=page &&
            IsWindowVisible(fg) && !IsIconic(fg) && IsWindowEnabled(fg);
    }
    void Park(){
        PhysicalPixels();
        if(!SameWindow() || !IsWindowEnabled(page) || !IsWindowVisible(page) ||
           !GetWindowPlacement(page,ref original))throw new Notice("该微信阅读窗口当前不可用。");
        var space=Position();
        int left=space.left,top=space.top;
        if(!Outside(space,32))throw new Notice("显示器布局已改变，未能找到屏幕外的阅读位置。");
        moved=true;
        int style=GetWindowLong(page,-20);
        if((style&NoActivate)==0){
            SetWindowLong(page,-20,style|NoActivate);
            addedNoActivate=(GetWindowLong(page,-20)&NoActivate)!=0;
            if(!addedNoActivate)throw new Notice("无法设置后台窗口状态。");
        }
        if(IsIconic(page) || original.command==3){
            var p=original;
            p.flags=0;p.command=4;
            p.normal=space;
            if(!SetWindowPlacement(page,ref p))throw new Notice("无法准备独立阅读窗口。");
        }
        if(!SameWindow() || !SetWindowPos(page,new IntPtr(1),left,top,1500,2000,0x50))
            throw new Notice("无法为本次下载准备后台阅读窗口。");
        Thread.Sleep(350);
        if(!SameWindow())throw new Notice("微信阅读窗口已关闭。");
        if(Active()){
            // Hiding can leave a Chromium window as the foreground owner even
            // when no pixels are visible. Let Windows pick the next window.
            ShowWindow(page,6);
            Thread.Sleep(460);
            if(!SameWindow() || !IsIconic(page))throw new Notice("微信阅读窗口无法暂时收起。");
            ShowWindow(page,4);
            if(!SameWindow() || !SetWindowPos(page,new IntPtr(1),left,top,1500,2000,0x50))
                throw new Notice("微信阅读窗口无法保持后台位置。");
            Thread.Sleep(320);
        }
        paused=true;
        EnableWindow(page,false);
        Thread.Sleep(320);
        if(!Offscreen())throw new Notice("后台窗口未能隔离，任务已停止。");
    }
    void Restore(){
        PhysicalPixels();
        if(!moved || !SameWindow())return;
        // Minimize before restoring coordinates. Do not activate a reader over the user's work.
        var p=original;
        p.command=7;
        p.flags=original.command==3 || (original.flags&2)!=0?2:0;
        try{
            if(!IsIconic(page)){
                ShowWindow(page,Active()?6:7);
                for(int wait=0;wait<8 && !IsIconic(page);wait++)Thread.Sleep(50);
            }
            if(!SetWindowPlacement(page,ref p)){
                ShowWindow(page,7);
                SetWindowPlacement(page,ref p);
            }
        }finally{
            if(SameWindow()){
                if(addedNoActivate)SetWindowLong(page,-20,GetWindowLong(page,-20)&~NoActivate);
                if(paused)EnableWindow(page,true);
            }
        }
        if(!SameWindow())return;
        var after=Placement.Empty();
        if(!IsWindowEnabled(page) || !GetWindowPlacement(page,ref after) || after.normal.left>=Right)
            throw new Notice("微信专窗未能恢复原位置，请从微信任务栏还原。");
        moved=paused=false;
    }
    internal static SurfaceAction AfterRestore(long elapsed,long stable,bool yielding,bool isolated,bool ready){
        if(!isolated || elapsed>=(yielding?500:1100))return SurfaceAction.Stop;
        if(ready && stable>=100 && elapsed>=(yielding?150:620))return SurfaceAction.Continue;
        return SurfaceAction.Wait;
    }
    // Chromium sometimes creates the new tab before it creates a render surface.
    // The placement owner performs this step itself so it can always restore the
    // original window on cancellation, an unexpected exit or a failed transition.
    bool RestoreSurface(bool yieldFocus=false){
        PhysicalPixels();
        transition=51;
        Rect area;
        if(!Offscreen() || !IsWindowVisible(page) ||
           !GetWindowRect(page,out area) || !Outside(area,12))return false;
        if(!yieldFocus && Active())return false;
        // Ask the reader to use its own Minimize command, the same operation
        // as the title-bar button. No input is sent to a document or chat.
        if(yieldFocus && Active()){
            IntPtr ignored;
            // A return value is not proof that the window actually minimized.
            SendMessageTimeout(page,0x0112,new IntPtr(0xF020),IntPtr.Zero,2,200,out ignored);
        }else if(!yieldFocus)ShowWindow(page,7);
        var watch=Stopwatch.StartNew();
        var transfer=new SurfaceTransfer(yieldFocus);
        for(;;){
            bool parked=IsIconic(page);
            bool safe=SameWindow() && !IsWindowEnabled(page) && Outside(area,12) &&
                (parked || (Offscreen() && IsWindowVisible(page)));
            var action=transfer.Observe(watch.ElapsedMilliseconds,safe,parked,Active(),HandedOff());
            transition=transfer.Stage;
            if(action==SurfaceAction.Stop)return false;
            if(action==SurfaceAction.Continue){
                if(!Offscreen() || !IsWindowVisible(page) || !HandedOff())return false;
                transition=0;return true;
            }
            if(action==SurfaceAction.Restore)break;
            if(action==SurfaceAction.Minimize && Offscreen() && IsWindowVisible(page) && Active()){
                ShowWindowAsync(page,6); // SW_MINIMIZE, only the leased reader
            }
            Thread.Sleep(25);
        }
        if(!IsIconic(page) || !HandedOff() || !SameWindow() || IsWindowEnabled(page) || !Outside(area,12))return false;
        transition=54;
        // Preserve the off-screen normal position. SetWindowPlacement can move
        // a normal rectangle back to the nearest monitor before the next call.
        ShowWindow(page,4); // SW_SHOWNOACTIVATE
        if(!SameWindow() ||
           !SetWindowPos(page,new IntPtr(1),area.left,area.top,area.right-area.left,area.bottom-area.top,0x50))return false;
        // Windows can briefly have no usable foreground window while the
        // renderer attaches. No UIA action is issued until it is stable again.
        var settling=Stopwatch.StartNew();
        long since=-1;
        for(;;){
            Thread.Sleep(25);
            long now=settling.ElapsedMilliseconds;
            bool isolated=Offscreen() && IsWindowVisible(page);
            bool ready=HandedOff();
            if(!ready)since=-1;
            else if(since<0)since=now;
            var action=AfterRestore(now,since<0?0:now-since,yieldFocus,isolated,ready);
            if(action==SurfaceAction.Stop){transition=isolated?55:54;return false;}
            if(action==SurfaceAction.Continue)break;
            // A refresh may itself induce a foreground request. Relinquish
            // this reader once. The yielding branch cannot recurse.
            if(!yieldFocus && !ready && Active())return RestoreSurface(true);
        }
        transition=0;return true;
    }
    public static int Watch(){
        ReadingWindow w=null;
        try{
            var command=(Console.ReadLine()??"").Split(' ');
            if(command.Length!=3)return 10;
            int parentId=Int32.Parse(command[0]);
            var target=new IntPtr(Int64.Parse(command[1]));
            int pageId=Int32.Parse(command[2]);
            string wanted=Console.ReadLine()??"";
            if(wanted.Length<2 || wanted.Length>1024)return 10;
            using(var parent=Process.GetProcessById(parentId))
            using(var app=Process.GetProcessById(pageId)){
                if(!String.Equals(parent.MainModule.FileName,Process.GetCurrentProcess().MainModule.FileName,StringComparison.OrdinalIgnoreCase) ||
                   app.ProcessName!="WeChatAppEx")return 10;
                w=new ReadingWindow(target,pageId);
                if(!w.SameWindow())return 11;
                var doc=Desktop.Wait(()=>Desktop.Documents(target,true).FirstOrDefault(d=>Tag(d)==wanted),4500);
                if(doc==null || parent.HasExited)return 11;
                w.Park();
                Console.WriteLine("parked");Console.Out.Flush();
                var released=new ManualResetEventSlim(false);
                var refresh=new AutoResetEvent(false);
                var thread=new Thread(()=>{
                    try{while(Console.ReadLine()=="refresh")refresh.Set();}
                    catch(IOException){}
                    finally{released.Set();}
                });
                thread.IsBackground=true;thread.Start();
                using(var focus=new FocusGuard(target,pageId,w.Offscreen,()=>w.RestoreSurface(true))){
                    while(!released.IsSet){
                        focus.Poll();
                        if(parent.HasExited || !w.Offscreen() || focus.Interrupted)break;
                        if(refresh.WaitOne(0)){
                            if(released.IsSet || !w.RestoreSurface())break;
                            Console.WriteLine("refreshed");Console.Out.Flush();
                        }
                    }
                    if(!parent.HasExited)Console.WriteLine("focus {0} {1} {2} {3} {4}",focus.Returns,focus.Rejected,focus.Longest,
                        focus.Interrupted || w.transition!=0,w.transition!=0?w.transition:focus.Reason);
                }
            }
        }catch(Exception){return 12;}
        finally{
            if(w!=null)try{w.Restore();}catch(Exception){try{Console.WriteLine("restore_error");}catch{}}
        }
        return 0;
    }
    static string Tag(AE d){
        var value=Desktop.Value(d);
        return value.StartsWith(Desktop.Profile)?"p"+Desktop.Strip(Desktop.Label(d)):"a"+Desktop.CleanUrl(value);
    }
    public static ReadingWindow Start(AE doc,int client){
        var h=Desktop.Target;
        int id;
        if(GetWindowThreadProcessId(h,out id)==0)throw new Notice("微信阅读窗口已关闭。");
        var w=new ReadingWindow(h,id);
        try{
            w.helper=Process.Start(new ProcessStartInfo(Process.GetCurrentProcess().MainModule.FileName,"--watch-reader"){
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,
                StandardOutputEncoding=new UTF8Encoding(false)
            });
            var input=w.helper.StandardInput.BaseStream;
            var bytes=Encoding.UTF8.GetBytes(String.Format("{0} {1} {2}\n{3}\n",Process.GetCurrentProcess().Id,h.ToInt64(),id,Tag(doc)));
            input.Write(bytes,0,bytes.Length);input.Flush();
            var reply=w.helper.StandardOutput.ReadLineAsync();
            if(!reply.Wait(12500) || reply.Result!="parked" || !w.Offscreen())
                throw new Notice("未能安全移到后台，已停止。可将目标文章单独打开后选择“使用微信当前页”。");
            // Return the one-time launch focus to the downloader only if that same reader
            // still owns it. Never bring anything forward during a background download.
            if(client>0 && w.Active()){
                try{
                    using(var owner=Process.GetProcessById(client)){
                        var mine=owner.MainWindowHandle;
                        if(mine!=IntPtr.Zero && Desktop.Class(mine).StartsWith("Qt") && IsWindowVisible(mine) &&
                            !IsIconic(mine) && w.Active())SetForegroundWindow(mine);
                    }
                }catch(ArgumentException){}catch(InvalidOperationException){}
            }
            var handoff=Stopwatch.StartNew();
            while(!w.HandedOff() && handoff.ElapsedMilliseconds<3500)Thread.Sleep(80);
            w.otherInFront=w.HandedOff();
            if(!w.otherInFront && client>0){
                using(var owner=Process.GetProcessById(client)){
                    var mine=owner.MainWindowHandle;
                    if(mine!=IntPtr.Zero && Desktop.Class(mine).StartsWith("Qt") && IsWindowVisible(mine) &&
                       !IsIconic(mine) && w.Active())SetForegroundWindow(mine);
                }
                Thread.Sleep(180);
                w.otherInFront=w.HandedOff();
            }
            if(!w.otherInFront)
                throw new Notice("微信阅读窗口仍占用前台，已停止。请先选中拾页，再重新开始。");
            return w;
        }catch{w.Dispose();throw;}
    }
    public void Check(){
        // One deadline covers both halves of a hand-off. Do not issue UIA
        // actions during that interval, even if the reader is briefly iconic.
        var wait=Stopwatch.StartNew();
        while(helper!=null && !helper.HasExited && SameWindow() && !IsWindowEnabled(page) &&
              (IsIconic(page) || (Offscreen() && (!IsWindowVisible(page) || !HandedOff()))) && wait.ElapsedMilliseconds<2550)
            Thread.Sleep(25);
        if(helper==null || helper.HasExited || !Offscreen() || !IsWindowVisible(page)){
            Dispose();
            if(Interrupted)throw new WindowProtection(Problem);
            throw new WindowProtection("微信阅读窗口已关闭、移动或显示器布局改变，已停止后台操作。");
        }
        if(!HandedOff())throw new WindowProtection("无法确认前台窗口，已停止以免打断工作。请保持桌面解锁。");
    }
    // Only the Windows idle interval is used. No keyboard hooks, key values,
    // cursor position, window titles, or input history are read or stored.
    internal static bool Busy(uint current,uint last){
        return unchecked(current-last)<650u;
    }
    public void WaitForPause(Action guard){
        var li=new LastInput{size=(uint)Marshal.SizeOf(typeof(LastInput))};
        var watch=Stopwatch.StartNew();
        long nextNotice=2200;
        while(GetLastInputInfo(ref li) && Busy(unchecked((uint)Environment.TickCount),li.tick)){
            guard();
            if(watch.ElapsedMilliseconds>=nextNotice){
                Reader.Status("正在等待键鼠短暂停顿，随后自动打开下一篇");
                nextNotice=watch.ElapsedMilliseconds+15000;
            }
            Thread.Sleep(125);
        }
        guard();
    }
    // Request exactly one transition for this leased reader. No page reload,
    // repeated article click, clipboard access or changes to other windows.
    public void RefreshView(){
        Check();
        if(Active() || !Offscreen() || !IsWindowVisible(page))throw new Notice("无法核对后台阅读窗口，已停止。");
        try{
            var output=helper.StandardInput.BaseStream;
            var bytes=Encoding.UTF8.GetBytes("refresh\n");
            output.Write(bytes,0,bytes.Length);output.Flush();
            earlyReport=helper.StandardOutput.ReadLine()??"";
        }catch(IOException){earlyReport="";}
        if(earlyReport!="refreshed"){
            // On failure the first line may already be the final guard report.
            // Preserve it when closing the helper rather than consuming it.
            Dispose();
            throw new WindowProtection(Interrupted?Problem:"无法在后台恢复阅读区，已停止。");
        }
        earlyReport="";
        Check();
        if(!IsWindowVisible(page))throw new Notice("后台阅读区尚未恢复，已停止。");
        Desktop.Access(page,true);
    }
    internal static string ProtectionMessage(int code){
        string reason;
        switch(code){
            case 51:reason="微信阅读窗口已变化";break;
            case 52:reason="微信阅读窗口未能收起";break;
            case 53:reason="微信已收起，未能确认前台窗口";break;
            case 54:reason="微信阅读区未能在屏幕外恢复";break;
            case 55:reason="恢复阅读区后前台窗口不稳定";break;
            case 2:reason="原前台窗口已变化";break;
            case 3:reason="微信连续请求前台";break;
            default:reason="未能交还前台焦点";break;
        }
        return reason+"（保护状态 "+code+"）。已安全停止，请选中原公众号主页后重试。";
    }
    public string Problem {get{
        if(RestoreFailed)return "微信阅读窗口未确认恢复，请从任务栏检查。"+(Reason!=0?ProtectionMessage(Reason):"");
        return ProtectionMessage(Reason);
    }}
    internal struct Report {
        public int Returned,Failed,Reason;
        public bool Interrupted,RestoreFailed;
    }
    internal static Report ParseReport(string first,string tail){
        var report=new Report();
        var log=(first??"")+"\n"+(tail??"");
        var stats=log.Split(new[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)
            .FirstOrDefault(s=>s.StartsWith("focus "));
        if(stats!=null){
            var parts=stats.Split(' ');
            if(parts.Length==6){
                Int32.TryParse(parts[1],out report.Returned);Int32.TryParse(parts[2],out report.Failed);
                Boolean.TryParse(parts[4],out report.Interrupted);
                Int32.TryParse(parts[5],out report.Reason);
            }
        }
        report.RestoreFailed=log.Contains("restore_error");
        report.Interrupted|=report.RestoreFailed || report.Reason!=0;
        return report;
    }
    public void Dispose(){
        var child=helper;
        if(child==null)return;
        helper=null;
        try{
            try{child.StandardInput.Close();}catch(IOException){}
            var log=child.WaitForExit(8500)?child.StandardOutput.ReadToEnd():"restore_error";
            var report=ParseReport(earlyReport,log);
            Returned=report.Returned;Failed=report.Failed;
            Reason=report.Reason;Interrupted=report.Interrupted;RestoreFailed=report.RestoreFailed;
        }finally{child.Dispose();}
    }
}
