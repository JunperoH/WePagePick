"""A small offline, formula-free OOXML writer for the browser's filtered view.

Only static workbook XML and inline strings are emitted. The Python desktop
exporter uses XlsxWriter. This code runs in a standalone browser with no CDN.
"""
WORKBOOK_JS=r"""
function makeWorkbook(columns, rows, partial) {
  const utf8=new TextEncoder();
  function xml(v) {
    return String(v).replace(/_x[0-9a-f]{4}_/gi,s=>"_x005F_"+s.slice(1))
      .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g,"")
      .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/\r/g,"&#13;");
  }
  function chunks(v){
    if(v.length<=32500) return [v];
    const parts=[];
    for(let i=0;i<v.length;){
      let end=Math.min(v.length,i+32500);
      if(end<v.length && /[\uD800-\uDBFF]/.test(v[end-1])) end--;
      parts.push(v.slice(i,end));i=end;
    }
    return parts;
  }
  function letter(i){
    let a="";
    for(i++;i>0;i=Math.floor((i-1)/26))a=String.fromCharCode(65+(i-1)%26)+a;
    return a;
  }
  const ns="http://schemas.openxmlformats.org/", ss=ns+"spreadsheetml/2006/main";
  const rel=ns+"officeDocument/2006/relationships";
  const mime="application/vnd.openxmlformats-officedocument.spreadsheetml.";
  const files={
    "[Content_Types].xml":'<Types xmlns="'+ns+'package/2006/content-types">'+
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'+
      '<Default Extension="xml" ContentType="application/xml"/>'+
      '<Override PartName="/xl/workbook.xml" ContentType="'+mime+'sheet.main+xml"/>'+
      [1,2].map(i=>'<Override PartName="/xl/worksheets/sheet'+i+'.xml" ContentType="'+mime+'worksheet+xml"/>').join("")+
      '<Override PartName="/xl/styles.xml" ContentType="'+mime+'styles+xml"/></Types>',
    "_rels/.rels":'<Relationships xmlns="'+ns+'package/2006/relationships"><Relationship Id="rId1" Type="'+rel+'/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    "xl/workbook.xml":'<workbook xmlns="'+ss+'" xmlns:r="'+rel+'"><bookViews><workbookView activeTab="1"/></bookViews>'+
      '<sheets><sheet name="统计汇总" sheetId="1" r:id="rId1"/><sheet name="文章明细" sheetId="2" r:id="rId2"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels":'<Relationships xmlns="'+ns+'package/2006/relationships">'+[1,2].map(i=>'<Relationship Id="rId'+i+'" Type="'+rel+'/worksheet" Target="worksheets/sheet'+i+'.xml"/>').join("")+
      '<Relationship Id="rId3" Type="'+rel+'/styles" Target="styles.xml"/></Relationships>',
    "xl/styles.xml":'<styleSheet xmlns="'+ss+'">'+
      '<fonts count="2"><font><sz val="10"/><name val="Microsoft YaHei"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="10"/><name val="Microsoft YaHei"/></font></fonts>'+
      '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF0B705E"/><bgColor indexed="64"/></patternFill></fill></fills>'+
      '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'+
      '<cellXfs count="2">'+[0,1].map(i=>'<xf numFmtId="0" fontId="'+i+'" fillId="'+(2*i)+'" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>').join("")+
      '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
  };
  function sheet(cols,values,detail){
    const meta=cols.flatMap(([k,name],idx)=>{
      let parts=1;
      for(const vals of values)if(vals[idx].length>32500)parts=Math.max(parts,chunks(vals[idx]).length);
      return Array.from({length:parts},(_,p)=>({idx,p,k,title:name+(p?"（续 "+(p+1)+"）":"")}));
    });
    let out='<worksheet xmlns="'+ss+'"><sheetViews><sheetView workbookViewId="0"'+(detail?' tabSelected="1"':'')+'><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>';
    meta.forEach(({k},i)=>{
      const w=({title:52,body:84,read:16,url:46,value:70,raw:42})[k]||23;
      out+='<col min="'+(i+1)+'" max="'+(i+1)+'" width="'+w+'" customWidth="1"/>';
    });
    out+='</cols><sheetData>';
    for(let j=-1;j<values.length;j++){
      const parts=j<0?[]:values[j].map(chunks),line=j+2;
      out+='<row r="'+line+'" ht="'+(j<0?32:parts.some(p=>p[0].length>90)?108:40)+'" customHeight="1">';
      meta.forEach(({idx,p,k,title},i)=>{
        const value=j<0?title:parts[idx][p]||"";
        const ref=letter(i)+line;
        if(j>=0 && ["read","like_num","old_like_num","chars"].includes(k) && /^\d{1,14}$/.test(value))
          out+='<c r="'+ref+'" t="n"><v>'+value+'</v></c>';
        else out+='<c r="'+ref+'" s="'+(j<0?1:0)+'" t="inlineStr"><is><t xml:space="preserve">'+xml(value)+'</t></is></c>';
      });
      out+='</row>';
    }
    return out+'</sheetData>'+(detail?'<autoFilter ref="A1:'+letter(meta.length-1)+(values.length+1)+'"/>':'')+'</worksheet>';
  }
  files["xl/worksheets/sheet1.xml"]=sheet([["key","项目"],["value","本次导出"]],[
    ["匹配文章",rows.length+" 篇"],["选定字段",columns.map(c=>c[1]).join("、")],
    ["范围",partial||"仅含当前筛选匹配的记录，覆盖全部分页。"],["数据说明","仅使用存档中的显示值。缺失信息标为未知。"]
  ],false);
  files["xl/worksheets/sheet2.xml"]=sheet(columns,rows,true);
  // ZIP store method, no dependencies and no remote requests.
  const table=new Uint32Array(256);
  for(let i=0;i<256;i++){
    let n=i;
    for(let j=0;j<8;j++)n=(n>>>1)^((n&1)?0xedb88320:0);
    table[i]=n;
  }
  const u16=n=>[n&255,n>>>8&255],u32=n=>[...u16(n),...u16(n>>>16)];
  const body=[],directory=[];
  let offset=0,size=0;
  for(const [key,content] of Object.entries(files)){
    const name=utf8.encode(key),data=utf8.encode(content);
    let crc=-1;
    for(const b of data)crc=table[(crc^b)&255]^(crc>>>8);
    const meta=[...u16(20),...u16(0),...u16(0),...u16(0),...u16(33),...u32(~crc),
      ...u32(data.length),...u32(data.length),...u16(name.length),...u16(0)];
    const head=new Uint8Array([...u32(0x04034b50),...meta,...name]);
    const entry=new Uint8Array([...u32(0x02014b50),...u16(20),...meta,...new Array(10).fill(0),...u32(offset),...name]);
    body.push(head,data);directory.push(entry);size+=entry.length;offset+=head.length+data.length;
  }
  const count=directory.length;
  const end=new Uint8Array([...u32(0x06054b50),...u32(0),...u16(count),...u16(count),...u32(size),...u32(offset),...u16(0)]);
  return new Blob([...body,...directory,end],{type:mime+"sheet"});
}
"""
