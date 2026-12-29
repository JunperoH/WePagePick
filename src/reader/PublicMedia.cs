// Only query accessibility properties of IMG children of the verified public article body.
// Standard IAccessible2 attribute getter, see https://github.com/LinuxA11y/IAccessible2/blob/master/api/Accessible2.idl
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Accessibility;

internal static class PublicMedia {
    const int Document=15, Group=20, Picture=40;
    [DllImport("oleacc.dll")]
    static extern int AccessibleObjectFromWindow(IntPtr hwnd,uint id,ref Guid iid,[MarshalAs(UnmanagedType.Interface)]out IAccessible acc);
    [DllImport("oleacc.dll")]
    static extern int AccessibleChildren(IAccessible a, int first, int count,
        [Out,MarshalAs(UnmanagedType.LPArray,SizeParamIndex=2)]object[] children, out int got);

    [ComImport, Guid("6D5140C1-7436-11CE-8034-00AA006009FA"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface Provider {
        [PreserveSig] int QueryService(ref Guid service,ref Guid iid,[MarshalAs(UnmanagedType.IUnknown)]out object obj);
    }
    [ComImport, Guid("E89F726E-C4F4-4C19-BB19-B647D7FA8478"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IA2 {
        // Skip IDispatch, IAccessible and the first 17 members of IAccessible2.
        void _VtblGap1_42();
        [PreserveSig] int attributes([MarshalAs(UnmanagedType.BStr)]out string value);
    }
    static string Attrs(IAccessible node) {
        try {
            var service=node as Provider;
            if(service==null)return "";
            var iid=typeof(IA2).GUID;
            foreach(var guid in new[]{typeof(IAccessible).GUID,iid}){
                object a;
                string attr;
                var id=guid;
                if(service.QueryService(ref id,ref iid,out a)==0 && a is IA2 &&
                   ((IA2)a).attributes(out attr)==0 && attr!=null)return attr;
            }
        }catch(COMException){}
        return "";
    }
    static string Src(string attributes) {
        Match m=Regex.Match(attributes,@"(?:^|;)src:((?:\\.|[^;\\])*)");
        if(!m.Success)return "";
        string value=Regex.Replace(m.Groups[1].Value,@"\\(.)","$1");
        if(value.StartsWith("//"))value="https:"+value;
        Uri uri;
        if(!Uri.TryCreate(value,UriKind.Absolute,out uri) || !uri.IsDefaultPort || uri.UserInfo.Length>0 ||
            (uri.Scheme!="https" && uri.Scheme!="http") ||
            !(uri.Host.EndsWith(".qpic.cn") || uri.Host.EndsWith(".qlogo.cn") || uri.Host=="res.wx.qq.com"))return "";
        return "https://"+uri.Host+uri.PathAndQuery;
    }
    static bool Walk(IAccessible a,int level,bool inside, List<string> result,ref int budget,bool gallery) {
        if(a==null || level>120 || --budget<0)return false;
        try {
            int role=Convert.ToInt32(a.get_accRole(0));
            if(level>0 && role==Document)return false;
            bool isRoot=!inside && (role==Group || role==0x424 || role==10 || role==0x41e) &&
                Regex.IsMatch(Attrs(a),gallery?@"(?:^|;)id:js_article;":@"(?:^|;)id:(js_content|js_article_content|js_text_content|js_share_content);");
            if(inside && role==Picture){
                result.Add(Src(Attrs(a)));
                return false;
            }
            if(role==41)return false;
            int n=Math.Min(a.accChildCount,5000);
            if(n<=0)return isRoot;
            var children=new object[n];
            int got;
            if(AccessibleChildren(a,0,n,children,out got)<0)return false;
            for(int i=0;i<got && budget>0;i++){
                if(gallery && isRoot){
                    var child=children[i] as IAccessible;
                    if(child==null)continue;
                    if(!Regex.IsMatch(Attrs(child),@"(?:^|;)id:(?:js_share_content_page_hd|img_swiper|img_swiper_content);"))break;
                    Walk(child,level+1,true,result,ref budget,false);
                    if(result.Count>0)break;
                    continue;
                }
                if(Walk(children[i] as IAccessible,level+1,inside||isRoot,result,ref budget,gallery) && !inside && !isRoot)
                    return true;
            }
            return isRoot;
        }catch(COMException){return false;}
    }
    static IAccessible LocateDocument(IAccessible a,string url,int depth,ref int limit) {
        if(a==null || depth>25 || --limit<0)return null;
        try{
            if(Convert.ToInt32(a.get_accRole(0))==Document)
                return Desktop.CleanUrl(a.get_accValue(0))==url?a:null;
            int n=Math.Min(a.accChildCount,250);
            if(n<=0)return null;
            var children=new object[n];
            int got;
            if(AccessibleChildren(a,0,n,children,out got)<0)return null;
            for(int i=0;i<got && limit>0;i++){
                var found=LocateDocument(children[i] as IAccessible,url,depth+1,ref limit);
                if(found!=null)return found;
            }
        }catch(COMException){}
        return null;
    }
    public static List<string> Sources(IntPtr parent,string url,int expected,bool gallery=false) {
        var list=new List<string>();
        if(expected<1 || url=="")return list;
        try {
            var handles=Desktop.Canvases(parent);
            handles.Add(parent);
            foreach(var h in handles){
                var g=typeof(IAccessible).GUID;
                IAccessible doc;
                int hr=AccessibleObjectFromWindow(h,0xfffffffc,ref g,out doc);
                if(hr!=0 || doc==null)continue;
                int limit=800;
                doc=LocateDocument(doc,url,0,ref limit);
                if(doc==null)continue;
                int budget=20000;
                Walk(doc,0,false,list,ref budget,gallery);
                if(list.Count==expected)return list;
                list.Clear(); // Keep the order exact. Never mix in avatars, reactions or thumbnails.
            }
        }catch(Exception){
            list.Clear();
        }
        return list;
    }
}
