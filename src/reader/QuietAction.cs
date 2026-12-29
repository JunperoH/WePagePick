// Background navigation is scoped to one verified public document. Use its standard
// MSAA action, never mouse/keyboard simulation. A click point is only used to locate
// the named accessible object within this document, not sent to the desktop.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Automation;
using Accessibility;
using AE=System.Windows.Automation.AutomationElement;

internal static class QuietAction {
    [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h,uint id,ref Guid iid,[MarshalAs(UnmanagedType.Interface)]out IAccessible obj);
    [DllImport("oleacc.dll")] static extern int AccessibleChildren(IAccessible a,int start,int n,
        [Out,MarshalAs(UnmanagedType.LPArray,SizeParamIndex=2)]object[] children,out int got);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr w);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h,uint flag);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,out int id);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern uint GetDpiForSystem();
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr h);
    static IEnumerable<double> Scales(){
        double system=96,window=96;
        try{system=GetDpiForSystem();window=GetDpiForWindow(Desktop.Target);}
        catch(EntryPointNotFoundException){}
        if(window==0 || system==0)return new[]{1.0};
        return new[]{1.0,system/96,96/system,window/96,96/window,system/window,window/system}.Distinct();
    }
    static bool SameBounds(System.Windows.Rect r,int x,int y,int w,int h){
        if(r.IsEmpty || w<=0 || h<=0)return false;
        Func<double,bool> fits=f=>Math.Abs(x*f-r.Left)<=4 && Math.Abs(y*f-r.Top)<=4 &&
            Math.Abs(w*f-r.Width)<=4 && Math.Abs(h*f-r.Height)<=4;
        if(fits(1.0))return true;
        // On mixed-DPI monitors UIA can report scaled coordinates while MSAA
        // exposes the same rectangle in device pixels. Accept only measured DPI
        // factors, and only when both axes, both dimensions and the label agree.
        return Scales().Any(fits);
    }

    static bool SameNode(IAccessible a,AE e,string label){
        int role=Convert.ToInt32(a.get_accRole(0));
        // Push button, link, text, tab, group, or the article's public byline.
        if(role!=43 && role!=30 && role!=37 && role!=20 && role!=41 && role!=42)return false;
        if(Desktop.Strip(a.get_accName(0))!=label)return false;
        int x,y,w,h;
        a.accLocation(out x,out y,out w,out h,0);
        var r=e.Current.BoundingRectangle;
        return SameBounds(r,x,y,w,h);
    }
    static IAccessible Hit(IAccessible root,AE e,string label,int x,int y){
        IAccessible a=root;
        for(int j=0;a!=null && j<28;j++){
            if(SameNode(a,e,label))return a;
            var b=a.accHitTest(x,y) as IAccessible;
            if(b==null || b==a)break;
            a=b;
        }
        for(int j=0;a!=null && a!=root && j<20;j++){
            if(SameNode(a,e,label))return a;
            if(Convert.ToInt32(a.get_accRole(0))==15)break;
            a=a.accParent as IAccessible;
        }
        return null;
    }
    static IAccessible Search(IAccessible node,AE e,string label,int depth,ref int budget){
        if(node==null || depth>24 || --budget<0)return null;
        int role=Convert.ToInt32(node.get_accRole(0));
        if(SameNode(node,e,label))return node;
        if(role==41 || role==40 || role==43 && depth>3)return null;
        int n=Math.Min(4000,node.accChildCount);
        if(n<1)return null;
        var children=new object[n];int got;
        if(AccessibleChildren(node,0,n,children,out got)<0)return null;
        for(int i=0;i<got && budget>0;i++){
            var match=Search(children[i] as IAccessible,e,label,depth+1,ref budget);
            if(match!=null)return match;
        }
        return null;
    }
    static bool InPane(IntPtr parent,IntPtr pane,AE doc,string url){
        if(parent!=Desktop.Target || IsWindowEnabled(parent) ||
           Desktop.Class(pane)!="Chrome_RenderWidgetHostHWND" || Desktop.Value(doc)!=url)return false;
        int client,owner;
        if(GetWindowThreadProcessId(parent,out client)==0 || GetWindowThreadProcessId(pane,out owner)==0 ||
            client!=owner || doc.Current.ProcessId!=client)return false;
        if(GetAncestor(pane,2)==parent)return true;
        // Chromium can detach an occluded renderer while keeping its document
        // in this exact tab. Reconfirm its accessibility identity under our
        // reader. Never act on a renderer visible in another window.
        if(IsWindowVisible(pane))return false;
        return Desktop.Documents(parent).Any(a=>Automation.Compare(a,doc) && Desktop.Value(a)==url &&
            TreeWalker.RawViewWalker.GetParent(a).Current.NativeWindowHandle==pane.ToInt32());
    }
    public static bool IsAttachedProfile(AE doc){
        string url=Desktop.Value(doc);
        if(!url.StartsWith(Desktop.Profile))return false;
        var host=TreeWalker.RawViewWalker.GetParent(doc);
        if(host==null)return false;
        var pane=new IntPtr(host.Current.NativeWindowHandle);
        return pane!=IntPtr.Zero && GetAncestor(pane,2)==Desktop.Target &&
            InPane(Desktop.Target,pane,doc,url);
    }
    // In long history views UIA can flatten a different number of header
    // controls than MSAA. The distance from the end stays stable even when a
    // previous group has expanded. This is a lookup hint only. Require the
    // same verified document, accessible label, role and measured rectangle.
    static IAccessible CardAt(IAccessible root,AE target,string label,string account,
                              int fromEnd,int depth,bool inside,ref int budget){
        if(root==null || depth>10 || --budget<0)return null;
        int role=Convert.ToInt32(root.get_accRole(0));
        if(role==15){
            if(inside || Desktop.Strip(root.get_accName(0))!=account)return null;
            inside=true;
        }
        int n=root.accChildCount;
        if(n<=0)return null;
        if(inside && n>=64 && fromEnd<=n){
            int at=n-fromEnd;
            var box=new object[1];int got;
            if(AccessibleChildren(root,at,1,box,out got)>=0 && got==1){
                var candidate=box[0] as IAccessible;
                if(candidate!=null && SameNode(candidate,target,label))return candidate;
            }
            return null;
        }
        if(n>24)return null;
        var children=new object[n];int actual;
        if(AccessibleChildren(root,0,n,children,out actual)<0)return null;
        for(int i=0;i<actual && budget>0;i++){
            var match=CardAt(children[i] as IAccessible,target,label,account,fromEnd,depth+1,inside,ref budget);
            if(match!=null)return match;
        }
        return null;
    }
    public static bool Invoke(AE doc, AE e, Action guard,int fromEnd=0){
        if(doc==null || e==null || !e.Current.IsEnabled)return false;
        string label=Desktop.Strip(Desktop.Label(e));
        string url=Desktop.Value(doc);
        if(label.Length==0 || (!url.StartsWith(Desktop.Profile) && Desktop.CleanUrl(url)==""))return false;
        var p=TreeWalker.RawViewWalker.GetParent(doc);
        if(p==null)return false;
        var parent=Desktop.Target;
        var pane=new IntPtr(p.Current.NativeWindowHandle);
        if(pane==IntPtr.Zero || !InPane(parent,pane,doc,url))return false;
        var g=typeof(IAccessible).GUID;
        IAccessible root;
        if(AccessibleObjectFromWindow(pane,0xfffffffc,ref g,out root)!=0 || root==null)return false;
        var r=e.Current.BoundingRectangle;
        if(fromEnd>0 && url.StartsWith(Desktop.Profile) && !r.IsEmpty && r.Width>0 && r.Height>0){
            IAccessible indexed=null;
            try{
                int remaining=48;
                indexed=CardAt(root,e,label,Desktop.Strip(Desktop.Label(doc)),fromEnd,0,false,ref remaining);
            }catch(COMException){}catch(ArgumentException){}
            if(indexed!=null){
                guard();
                if(!InPane(parent,pane,doc,url) || Desktop.Strip(Desktop.Label(e))!=label ||
                    !SameNode(indexed,e,label))return false;
                indexed.accDoDefaultAction(0);
                return true;
            }
        }
        // For accounts with thousands of articles the wanted card might be
        // outside the viewport. Scroll this specific element into its own pane.
        if(r.IsEmpty || r.Width<1 || r.Height<1 || (url.StartsWith(Desktop.Profile) && e.Current.IsOffscreen)){
            guard();
            if(Desktop.Scroll(e)){
                Thread.Sleep(420);
                for(int i=0;i<6 && e.Current.IsOffscreen;i++){guard();Thread.Sleep(150);}
            }
            r=e.Current.BoundingRectangle;
        }
        if(r.IsEmpty || r.Width<1 || r.Height<1)return false;
        IAccessible match=null;
        if(!e.Current.IsOffscreen){
            foreach(double factor in Scales()){
                try{match=Hit(root,e,label,(int)((r.Left+r.Width/2)*factor),(int)((r.Top+r.Height/2)*factor));}
                catch(COMException){}
                if(match!=null)break;
            }
        }
        if(match==null){
            int budget=2600;
            match=Search(root,e,label,0,ref budget);
        }
        if(match==null || Desktop.Strip(Desktop.Label(e))!=label || !SameNode(match,e,label) ||
           !InPane(parent,pane,doc,url))return false;
        guard();
        match.accDoDefaultAction(0);
        return true;
    }
    public static Dictionary<string,AE> Tabs(){
        var map=new Dictionary<string,AE>();
        var strip=Desktop.Find(AE.FromHandle(Desktop.Target),Desktop.Cls("FlueTabContainer"));
        if(strip==null)return map;
        foreach(AE tab in strip.FindAll(TreeScope.Children,Desktop.Cls("Tab")))
            map.Add(String.Join(".",tab.GetRuntimeId()),tab);
        return map;
    }
    static bool CloseTabButton(AE tab,AE button,Action guard){
        var parent=Desktop.Target;
        if(IsWindowEnabled(parent))return false;
        var box=tab.Current.BoundingRectangle;
        var r=button.Current.BoundingRectangle;
        if(r.IsEmpty || box.IsEmpty || !box.Contains(r) || r.Width<1 || r.Height<1)return false;
        IAccessible root;
        var id=typeof(IAccessible).GUID;
        if(AccessibleObjectFromWindow(parent,0xfffffffc,ref id,out root)!=0 || root==null)return false;
        IAccessible match=Hit(root,button,"关闭",(int)(r.Left+r.Width/2),(int)(r.Top+r.Height/2));
        if(match==null){
            int budget=660;
            match=FindTabControl(root,button,0,ref budget);
            if(match==null)return false;
        }
        bool belongs=false;
        var a=match.accParent as IAccessible;
        for(int level=0;level<4 && a!=null && a!=root;level++){
            int x,y,w,h;
            a.accLocation(out x,out y,out w,out h,0);
            if(SameBounds(box,x,y,w,h)){
                belongs=true;break;
            }
            a=a.accParent as IAccessible;
        }
        if(!belongs || button.Current.BoundingRectangle!=r || !SameNode(match,button,"关闭"))return false;
        guard();
        match.accDoDefaultAction(0);
        return true;
    }
    static IAccessible FindTabControl(IAccessible a,AE button,int level,ref int left){
        if(a==null || --left<0 || level>22)return null;
        int role=Convert.ToInt32(a.get_accRole(0));
        if(role==15 || role==40 || role==41)return null;
        if(role==43)return SameNode(a,button,"关闭")?a:null;
        int count=Math.Min(500,a.accChildCount);
        if(count<=0)return null;
        var children=new object[count];int got;
        if(AccessibleChildren(a,0,count,children,out got)<0)return null;
        for(int i=0;i<got && left>0;i++){
            var result=FindTabControl(children[i] as IAccessible,button,level+1,ref left);
            if(result!=null)return result;
        }
        return null;
    }
    public static bool CloseAdded(Dictionary<string,AE> prior, Func<bool> correctPage, Action guard){
        if(prior.Count<1 || !correctPage())return false;
        var tabs=Tabs();
        if(tabs.Count!=prior.Count+1 || !prior.Keys.All(tabs.ContainsKey))return false;
        var added=tabs.Single(k=>!prior.ContainsKey(k.Key));
        var closing=added.Value.FindAll(Desktop.Below,new AndCondition(Desktop.Button,Desktop.Cls("ImageButton"),Desktop.Name("关闭")));
        if(closing.Count!=1 || !correctPage())return false;
        var after=Tabs();
        if(!after.Keys.OrderBy(s=>s).SequenceEqual(tabs.Keys.OrderBy(s=>s)))return false;
        guard();
        if(!CloseTabButton(added.Value,closing[0],guard))return false;
        for(int i=0;i<15;i++){
            Thread.Sleep(185);
            after=Tabs();
            if(after.Count==prior.Count && prior.Keys.All(after.ContainsKey))return true;
        }
        return false;
    }
}
