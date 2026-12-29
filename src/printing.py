"""Print reflowed copies with embedded Chinese font subsets and image content."""
from io import BytesIO
import os
from pathlib import Path
import re
from html import escape
from xml.sax.saxutils import escape as xml_escape

from articles import ArticleError
from public_web import pdf_picture
from publish import reading_info

BLUE = "#116B60"
INK = "#182C33"
GRAY = "#536970"


def register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    directory = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for label, names in [("ShiyeText", ["msyh.ttc","simhei.ttf","simsun.ttc"]),
                         ("ShiyeBold", ["msyhbd.ttc","simhei.ttf","msyh.ttc","simsun.ttc"])]:
        if label in pdfmetrics.getRegisteredFontNames():
            continue
        for name in names:
            if (directory / name).is_file():
                try:
                    pdfmetrics.registerFont(TTFont(label, str(directory / name), subfontIndex=0))
                    break
                except Exception:
                    continue
        else:
            raise ArticleError("系统缺少可用于 PDF 的中文字体")


def plain_pdf(text):
    return xml_escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", "", str(text)))


def pdf_article(a, types, note):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Flowable, Image as PdfImage
    from reportlab.lib.utils import ImageReader
    register_fonts()
    class ArticlePicture(PdfImage):
        """Keep a tall illustration with preceding text if it fits legibly."""
        def wrap(self, available_width, available_height):
            width, height = self._preferred
            scale = min(1, available_width/width)
            fit = (available_height-9) / height
            if 0.68 <= fit < scale:
                scale = fit
            self.drawWidth, self.drawHeight = width*scale, height*scale
            return self.drawWidth, self.drawHeight

    class TallPicture(Flowable):
        """Clip one PDF image across pages with no repeated or missing rows."""
        def __init__(self,picture,w,h,scale,contrast,top=0,bottom=None):
            super().__init__()
            self.picture=picture
            self.w,self.h=w,h
            self.scale,self.contrast=scale,contrast
            self.top=top
            self.bottom=bottom if bottom is not None else h
            self.width=w*scale
            self.height=(self.bottom-self.top)*scale
            self.hAlign="CENTER"

        def split(self,available_width,available_height):
            if available_height<180:
                return []
            end=min(self.bottom-1,self.top+int((available_height-1)/self.scale))
            if end<=self.top:
                return []
            # Prefer low-contrast gutters near the bottom of the available space.
            extent=end-self.top
            start=self.top+int(extent*0.81)
            def cost(line):
                samples=self.contrast[max(0,line-4):line+4]
                return sum(samples)/len(samples)+32*(end-line)/extent
            cut=min(range(start,end+1),key=cost)
            return [TallPicture(self.picture,self.w,self.h,self.scale,self.contrast,first,last)
                    for first,last in ((self.top,cut),(cut,self.bottom))]

        def draw(self):
            c=self.canv
            c.saveState()
            try:
                clip=c.beginPath()
                clip.rect(0,0,self.width,self.height)
                c.clipPath(clip,stroke=0,fill=0)
                c.drawImage(self.picture,0,(self.bottom-self.h)*self.scale,self.width,self.h*self.scale)
            finally:
                c.restoreState()

    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, title=a.title, author=a.metadata_author or a.byline_raw, subject=a.url,
                            leftMargin=56, rightMargin=56, topMargin=59, bottomMargin=58, pageCompression=1)
    def style(name, size=11.5, height=21, color=INK, bold=False, **kw):
        return ParagraphStyle(name, fontName="ShiyeBold" if bold else "ShiyeText",
                              fontSize=size, leading=height, textColor=colors.HexColor(color), wordWrap="CJK",
                              spaceAfter=10, splitLongWords=1, **kw)
    styles = {"title":style("title",21,31,bold=True), "info":style("info",9,16,GRAY),
              "text":style("body"), "heading":style("h",15,24,BLUE,True,spaceBefore=10),
              "quote":style("quote",11,20,BLUE,leftIndent=18),
              "item":style("item",leftIndent=12), "caption":style("caption",9,15,GRAY)}
    story = [Paragraph(plain_pdf(a.title),styles["title"])]
    fields = [plain_pdf(s) for s in [a.account,a.published,reading_info(a)] if s]
    if a.url:
        fields.append(f'<link href="{escape(a.url)}" color="{BLUE}">查看微信原文</link>')
    story.extend([Paragraph("　·　".join(fields), styles["info"]),Spacer(1,9)])
    for label,value in (("页眉署名",a.byline_raw),("网页标注作者",a.metadata_author if a.metadata_author!=a.byline_raw else "")):
        if value:
            story.extend([Paragraph(plain_pdf(label+"　"+value),styles["info"]),Spacer(1,6)])
    for part in a.parts:
        if part.kind == "image":
            if part.value not in types:
                story.append(Paragraph("（此处配图未能保存）",styles["info"]))
                continue
            try:
                data,w,h = pdf_picture(a.media[part.value])
                scale = min(1.0, (doc.width-14)/w)
                if h>2.8*w and scale*h>doc.height-36:
                    from PIL import Image
                    with Image.open(BytesIO(data.getvalue())) as pic:
                        luminance=pic.convert("L").resize((96,h)).tobytes()
                    contrast=[max(luminance[i:i+96])-min(luminance[i:i+96])
                              for i in range(0,len(luminance),96)]
                    img=TallPicture(ImageReader(data),w,h,scale,contrast)
                else:
                    scale = min(scale, (doc.height-36)/h)
                    img = ArticlePicture(data, w*scale, h*scale, lazy=0)
                    img._preferred = (w*scale, h*scale)
                img.hAlign = "CENTER"
                story.extend([img,Spacer(1,8)])
            except Exception as exc:
                raise ArticleError("PDF 配图解码失败") from exc
        else:
            story.append(Paragraph(("•　" if part.kind=="item" else "") + plain_pdf(part.value),
                                   styles.get(part.kind,styles["text"])))
    if note:
        story.append(Paragraph(plain_pdf(note),styles["info"]))
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#D9E4E2"))
        canvas.line(56,42,A4[0]-56,42)
        canvas.setFont("ShiyeText",8.5)
        canvas.setFillColor(colors.HexColor(GRAY))
        canvas.drawString(56,26,(a.account or "微信文章")[:25] + "     " + (a.published or "")[:10])
        canvas.drawRightString(A4[0]-56,26,f"第 {doc.page} 页")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
