import os
from pathlib import Path
import sys
from io import BytesIO
from PIL import Image
os.environ["QT_QPA_PLATFORM"]="offscreen"
from PySide6.QtCore import QBuffer
from PySide6.QtWidgets import QApplication
from artwork import mark
app=QApplication([])
buf=QBuffer()
buf.open(QBuffer.WriteOnly)
mark(256).save(buf,"PNG")
Image.open(BytesIO(bytes(buf.data()))).save(Path(sys.argv[1]),format="ICO",
    sizes=[(n,n) for n in (16,20,24,32,40,48,64,96,128,256)],bitmap_format="png")
