"""Small original, resolution-independent program and toolbar icons."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QIcon, QPixmap, QColor, QPen, QPainter, QPainterPath, QLinearGradient, QPolygonF


def mark(size, illustrated=False):
    pm=QPixmap(size,size)
    pm.fill(Qt.transparent)
    p=QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size/100,size/100)
    p.setPen(Qt.NoPen)
    if illustrated:
        p.setBrush(QColor("#E7F4F0"))
        p.drawEllipse(QRectF(2,2,96,96))
        p.translate(13,10)
        p.scale(.76,.76)
    else:
        g=QLinearGradient(16,0,84,100)
        g.setColorAt(0,QColor("#00967C"))
        g.setColorAt(1,QColor("#075952"))
        p.setBrush(g)
        p.drawRoundedRect(QRectF(2,2,96,96),23,23)
    p.save()
    p.translate(45,51)
    p.rotate(-12)
    p.setBrush(QColor("#91D6C4"))
    p.drawRoundedRect(QRectF(-23,-30,46,60),6,6)
    p.restore()
    p.setBrush(QColor("white"))
    if illustrated:
        p.setPen(QPen(QColor("#6EB6A9"),1.8))
    p.drawRoundedRect(QRectF(32,19,48,63),6,6)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#097666"))
    for y,w in ((33,26),(42,21),(51,12)):
        p.drawRoundedRect(QRectF(42,y,w,3.8),1.8,1.8)
    p.setBrush(QColor("#E99B54") if illustrated else QColor("#F2AE68"))
    p.drawPolygon(QPolygonF([QPointF(x,y) for x,y in ((58,52),(71,52),(71,84),(64.5,78),(58,84))]))
    if illustrated:
        p.setPen(QPen(QColor("#338D7D"),2.8,Qt.SolidLine,Qt.RoundCap))
        for x,y in [(19,21),(86,58)]:
            p.drawLine(x-4,y,x+4,y)
            p.drawLine(x,y-4,x,y+4)
    p.end()
    return pm


def icon(key,color="#247669",size=20):
    if key=="app":
        i=QIcon()
        for n in (16,24,32,48,64,96,128,256):
            i.addPixmap(mark(n))
        return i
    pm=QPixmap(size*3,size*3)
    pm.fill(Qt.transparent)
    p=QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size*3/24,size*3/24)
    p.setPen(QPen(QColor(color),1.85,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    def line(*xy):
        p.drawPolyline(QPolygonF([QPointF(x,y) for x,y in xy]))
    if key=="folder":
        line((2,19),(2,5),(9,5),(12,8),(21,8),(21,19),(2,19))
        line((2,11),(21,11))
    elif key=="download":
        line((12,3),(12,15))
        line((7,10),(12,15),(17,10))
        line((4,15),(4,20),(20,20),(20,15))
    elif key=="stop":
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(5,5,14,14),2,2)
    elif key=="help":
        p.drawEllipse(QRectF(2.5,2.5,19,19))
        path=QPainterPath(QPointF(9,9))
        path.cubicTo(9,5,16,5,15,10)
        path.cubicTo(14.7,11.9,12,11.2,12,14)
        p.drawPath(path)
        p.drawPoint(12,17)
    elif key=="sheet":
        p.drawRoundedRect(QRectF(3,3,18,18),2,2)
        line((3,9),(21,9));line((3,15),(21,15));line((10,9),(10,21))
    elif key=="done":
        p.drawEllipse(QRectF(2.5,2.5,19,19))
        line((7.7,12),(10.8,15.2),(16.5,9))
    elif key=="info":
        p.drawEllipse(QRectF(2.5,2.5,19,19));line((12,7),(12,13));p.drawPoint(12,17)
    elif key=="arrow":
        line((6,9),(12,15),(18,9))
    p.end()
    pm.setDevicePixelRatio(3)
    return QIcon(pm)
