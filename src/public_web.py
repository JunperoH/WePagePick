"""Ordinary public GETs only. No account, session import, cookies or private API."""
from __future__ import annotations

from io import BytesIO
import re
import socket
import ssl
from functools import lru_cache
from urllib.error import URLError, HTTPError
from urllib.parse import urlsplit, urljoin
from urllib.request import Request, HTTPRedirectHandler, HTTPSHandler, build_opener
import warnings

from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from articles import (ArticleError, MAX_IMAGE, MAX_MARKUP, SITE, normalize_url,
                      identity, image_url, parse_page, tidy)


class Verification(ArticleError):
    pass


class SafeRedirect(HTTPRedirectHandler):
    max_redirections = 4

    def __init__(self, media=False):
        self.media = media

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urljoin(req.full_url, newurl)
        target = urlsplit(dest)
        if target.scheme != "https" or target.username or target.password or target.port is not None:
            raise ArticleError("网页跳转到了不支持的地址")
        if self.media:
            if not image_url(dest):
                raise ArticleError("配图不在微信公开图片域名下")
        elif target.hostname != SITE or not normalize_url(dest, allow_album=True):
            if re.search(r"captcha|wappoc|verify|weixin110|login", dest, flags=re.I):
                raise Verification("微信要求在官方页面验证，已停止网页读取")
            raise ArticleError("链接未指向可读取的微信文章")
        return super().redirect_request(req, fp, code, msg, headers, dest)


@lru_cache(maxsize=1)
def verified_tls():
    # Reuse only the local trust store. Requests do not import cookies or sessions.
    return ssl.create_default_context()


def get(url: str, *, media=False):
    addr = image_url(url) if media else normalize_url(url, allow_album=True)
    if not addr:
        raise ArticleError("地址无效")
    cap = MAX_IMAGE if media else MAX_MARKUP
    req = Request(addr, headers={"User-Agent": "Shiye/1.2 (+Windows; public article reader)",
                                 "Accept": "image/*" if media else "text/html,application/xhtml+xml"})
    try:
        opener = build_opener(SafeRedirect(media), HTTPSHandler(context=verified_tls()))
        with opener.open(req, timeout=12 if media else 18) as response:
            kind = response.headers.get_content_type()
            if media and not (kind.startswith("image/") or kind == "application/octet-stream"):
                raise ArticleError("未收到有效图片")
            data = response.read(cap + 1)
            if not data or len(data) > cap:
                raise ArticleError("内容为空或文件过大")
            return data
    except HTTPError as exc:
        if exc.code in (401, 403, 429):
            raise Verification("来源限制了访问，已停止相应请求") from None
        raise ArticleError(f"网页暂不可用（HTTP {exc.code}）") from None
    except (URLError, socket.timeout, TimeoutError, ssl.SSLError, OSError, ValueError) as exc:
        raise ArticleError("连接超时或网络不可用") from exc


def public_page(url: str):
    html = get(url).decode("utf-8-sig", "replace")
    try:
        return parse_page(html, url)
    except ArticleError as exc:
        if "验证" in str(exc):
            raise Verification("微信要求验证，网页读取已停止") from exc
        raise


def album_links(url: str):
    # Only links present in the published collection page itself are in scope.
    doc = BeautifulSoup(get(url).decode("utf-8-sig", "replace"), "html.parser")
    if re.search("环境异常|请完成验证|安全验证|操作频繁", tidy(doc.get_text(" ", strip=True))[:600]):
        raise Verification("微信要求验证，合集读取已停止")
    links = {}
    for node in doc.select("a[href], [data-link], [data-url]"):
        for key in ("href", "data-link", "data-url"):
            clean = normalize_url(urljoin(url, node.get(key, "")))
            if clean:
                links[identity(clean)] = clean
    if not links:
        raise ArticleError("公开合集页没有提供可直接读取的文章链接")
    return list(links.values())


def check_image(data: bytes):
    """Verify raster data and strip active/unsupported formats. Never render supplied HTML as an image."""
    if len(data) > MAX_IMAGE:
        raise ArticleError("单张配图过大")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=("PNG", "JPEG", "GIF", "WEBP", "BMP", "AVIF")) as image:
                if image.width * image.height > 36_000_000 or min(image.size) < 1:
                    raise ArticleError("配图尺寸超限")
                kind = image.format
                image.verify()
        return {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "BMP": "bmp", "GIF": "gif", "AVIF": "avif"}[kind]
    except Exception as exc:
        raise ArticleError("配图无法解码或尺寸超限") from exc


def pdf_picture(data: bytes):
    with Image.open(BytesIO(data)) as image:
        image.seek(0)
        # Preserve small print in vertical infographics that span several A4 pages.
        image.thumbnail((1600, 11500) if image.height>image.width*2.8 else (1700, 5200))
        decoded = ImageOps.exif_transpose(image)
        out = BytesIO()
        if decoded.mode in ("RGBA", "LA", "P"):
            source = decoded.convert("RGBA")
            rgb = Image.new("RGB", decoded.size, "white")
            rgb.paste(source, mask=source.getchannel("A"))
        else:
            rgb = decoded.convert("RGB")
        rgb.save(out, format="JPEG", quality=88)
        out.seek(0)
        return out, rgb.width, rgb.height
