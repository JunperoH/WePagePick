// Watches only EVENT_SYSTEM_FOREGROUND notifications for the leased reader PID.
// No injection, keyboard hooks, window contents, history, or global foreground lock.
// If the reader explicitly activates itself, return to the still-live app that had
// focus immediately beforehand. Never bring an app over another user-selected app.
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

internal sealed class FocusGuard : IDisposable {
    delegate void Notify(IntPtr hook,uint kind,IntPtr w,int obj,int child,uint thread,uint tick);
    [DllImport("user32.dll")]static extern IntPtr SetWinEventHook(uint min,uint max,IntPtr dll,Notify fn,uint pid,uint tid,uint flags);
    [DllImport("user32.dll")]static extern bool UnhookWinEvent(IntPtr handle);
    [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")]static extern IntPtr GetAncestor(IntPtr h,uint kind);
    [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out int pid);
    [DllImport("user32.dll")]static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")]static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")]static extern uint MsgWaitForMultipleObjectsEx(uint n,IntPtr handles,uint ms,uint input,uint flags);
    [StructLayout(LayoutKind.Sequential)]struct Msg{
        public IntPtr h;
        public uint number;
        public UIntPtr w;
        public IntPtr l;
        public uint time;
        public int x,y;
        public uint reserved;
    }
    [DllImport("user32.dll")]static extern bool PeekMessage(out Msg msg,IntPtr h,uint first,uint last,uint mode);
    [DllImport("user32.dll")]static extern IntPtr DispatchMessage(ref Msg msg);

    readonly IntPtr reader;
    readonly Func<bool> isolated;
    readonly Func<bool> yieldReader;
    readonly Notify callback;
    IntPtr listener,previous;
    int previousPid;
    uint previousThread;
    bool handling;
    long remembered,attempted;
    int retries;
    readonly Stopwatch timer=Stopwatch.StartNew();
    public int Returns,Rejected;
    public int Reason;
    public long Longest;
    public bool Interrupted;
    public FocusGuard(IntPtr reader,int pid,Func<bool> isolated,Func<bool> yieldReader){
        this.reader=reader;
        this.isolated=isolated;
        this.yieldReader=yieldReader;
        callback=Activated;
        listener=SetWinEventHook(3,3,IntPtr.Zero,callback,(uint)pid,0,0);
        Check();
    }
    bool Mine(IntPtr h){return h==reader || (h!=IntPtr.Zero && GetAncestor(h,2)==reader);}
    static bool Usable(IntPtr h){return h!=IntPtr.Zero && IsWindowVisible(h) && !IsIconic(h) && IsWindowEnabled(h);}
    void Activated(IntPtr hook,uint kind,IntPtr w,int obj,int child,uint tid,uint tick){
        if(kind!=3 || handling || !Mine(w))return;
        try{Check();}catch{Reason=1;Interrupted=true;}
    }
    void Check(){
        if(handling || Interrupted)return;
        var current=GetForegroundWindow();
        if(!Mine(current)){
            if(Usable(current)){
                previous=current;
                previousThread=GetWindowThreadProcessId(current,out previousPid);
                remembered=timer.ElapsedMilliseconds;
            }else if(timer.ElapsedMilliseconds-remembered>70)previous=IntPtr.Zero;
            return;
        }
        if(previous==IntPtr.Zero || !isolated())return;
        int pid;
        if(!Usable(previous) || GetWindowThreadProcessId(previous,out pid)!=previousThread ||
            previousThread==0 || pid!=previousPid || timer.ElapsedMilliseconds-remembered>180){
            Reason=2;Interrupted=true;return;
        }
        handling=true;
        try{
            // A single tab may activate twice in rapid succession. A third
            // request is treated as a conflict and stops this reader.
            if(timer.ElapsedMilliseconds-attempted>=1450)retries=0;
            if(++retries>2){Reason=3;Interrupted=true;return;}
            attempted=timer.ElapsedMilliseconds;
            // Creating one tab may produce a pair of foreground events while
            // the renderer attaches. Coalesce those events, then revalidate
            // both windows before a single request to restore the previous one.
            Thread.Sleep(55);
            if(!Mine(GetForegroundWindow()))return;
            if(!isolated() || !Usable(previous) || GetWindowThreadProcessId(previous,out pid)!=previousThread ||
               pid!=previousPid || timer.ElapsedMilliseconds-remembered>180){Reason=2;Interrupted=true;return;}
            bool ok=SetForegroundWindow(previous);
            if(!ok && Mine(GetForegroundWindow()) && isolated()){
                // Windows can deny a background application the ability to activate
                // another process. In that case relinquish only our reader, letting
                // Windows reactivate the previous usable window by itself.
                if(!yieldReader()){Reason=5;Rejected++;Interrupted=true;return;}
            }
            if(ok)for(int i=0;i<20 && Mine(GetForegroundWindow());i++)Thread.Sleep(4);
            if(Mine(GetForegroundWindow())){Reason=ok?4:5;Rejected++;Interrupted=true;}
            else {Returns++;Longest=Math.Max(Longest,timer.ElapsedMilliseconds-attempted);}
        }finally{handling=false;}
    }
    public void Poll(){
        MsgWaitForMultipleObjectsEx(0,IntPtr.Zero,12,0x04ff,4);
        Msg msg;
        for(int i=0;i<20 && PeekMessage(out msg,IntPtr.Zero,0,0,1);i++)DispatchMessage(ref msg);
        Check();
    }
    public void Dispose(){
        if(listener!=IntPtr.Zero){UnhookWinEvent(listener);listener=IntPtr.Zero;}
        GC.KeepAlive(callback);
    }
}
