"""Optional interrupted-job recovery. Public metadata and file fingerprints only."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import file_digest
from pathlib import Path
import json
import re
import shutil
import sqlite3

from articles import account_id, identity, normalize_url
from bylines import has_body, body_from_text
from publish import Entry

NAME = "拾页续传记录.db"
SUFFIXES = {"html", "pdf", "md","txt"}
ERRORS = (ValueError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error, RuntimeError)


def key_for(day, title):
    return day[:10] + "\n" + re.sub(r"[\s\u200b\ufeff\u2060]", "", title)


def profile(cfg):
    return json.dumps([2, cfg.scope, cfg.words, sorted(cfg.formats), cfg.images], ensure_ascii=False)


def digest(path):
    with path.open("rb") as src:
        return file_digest(src, "sha256").hexdigest()


def assets(root: Path, row: Entry, cfg):
    if not row.url or normalize_url(row.url) != row.url or not account_id(row.url):
        raise ValueError("missing publisher")
    if not row.published or not row.title or not row.account or not row.measured:
        raise ValueError("unidentified article")
    if row.state not in ("已保存", "已续传") or not row.count or set(row.files) != set(cfg.formats):
        raise ValueError("incomplete output")
    if not row.files or not set(row.files).issubset(SUFFIXES):
        raise ValueError("formats")
    if not isinstance(row.bylines,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in row.bylines.items()):
        raise ValueError("invalid byline fields")
    if "txt" in cfg.formats and not row.body_chars:
        raise ValueError("missing analysis text")
    base = root / "文章"
    if base.resolve().parent != root.resolve() or base.is_symlink():
        raise ValueError("moved folder")
    files = []
    for fmt, name in row.files.items():
        p = root / name
        if (str(Path(name).parent) != "文章" or ":" in name or p.suffix != "." + fmt
            or p.is_symlink() or p.resolve().parent != base.resolve() or not p.is_file()):
            raise ValueError("unsafe filename")
        files.append(p)
        if fmt == "md" and row.images:
            photos = p.parent / (p.stem + "_配图")
            if not photos.is_dir() or photos.is_symlink() or photos.resolve().parent != base.resolve():
                raise ValueError("moved images")
            imgs = [k for k in photos.iterdir() if re.fullmatch(r"\d+\.(jpg|jpeg|gif|png|webp|avif|bmp)", k.name)]
            if not imgs or any(k.is_symlink() or not k.is_file() or k.resolve().parent != photos.resolve() for k in imgs):
                raise ValueError("missing images")
            files.extend(imgs)
    return {f.relative_to(root).as_posix(): f for f in files}


def record(root, row, cfg):
    if "txt" in cfg.formats and not has_body(row.body,row.bylines):
        return
    if not account_id(row.url) or row.state not in ("已保存", "已续传") or not row.published or not row.measured:
        return
    mapping = assets(root, row, cfg)
    saved=asdict(row)
    saved.pop("body",None)
    document = dict(row=saved, fingerprints={name: digest(f) for name, f in mapping.items()})
    path = root / NAME
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError("checkpoint location")
    db = sqlite3.connect(path, timeout=1)
    try:
        with db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("CREATE TABLE IF NOT EXISTS saved (link TEXT PRIMARY KEY, conditions TEXT, data TEXT)")
            db.execute("INSERT OR REPLACE INTO saved VALUES (?,?,?)",
                       (identity(row.url), profile(cfg), json.dumps(document, ensure_ascii=False)))
    finally:
        db.close()


@dataclass
class Kept:
    root: Path
    row: Entry
    fingerprints: dict

    def check(self, cfg):
        names = assets(self.root, self.row, cfg)
        if set(names) != set(self.fingerprints) or any(digest(f) != self.fingerprints[k] for k, f in names.items()):
            raise ValueError("local copy changed")
        if "txt" in cfg.formats:
            self.row.body=body_from_text(names[self.row.files["txt"]].read_bytes())
            if not has_body(self.row.body,self.row.bylines) or len(self.row.body)!=self.row.body_chars:
                raise ValueError("incomplete analysis text")
        return names

    def restore(self, target: Path, cfg):
        names = self.check(cfg)
        for name, file in names.items():
            dest = target / name
            if target.resolve() not in dest.resolve().parents or dest.exists() or dest.is_symlink():
                raise ValueError("destination changed")
            dest.parent.mkdir(exist_ok=True, parents=True)
            with file.open("rb") as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
        self.row.state = "已续传"
        memo = "续传沿用原采集时间和阅读量"
        if memo not in self.row.note:
            self.row.note = " · ".join(v for v in (self.row.note, memo) if v)
        return self.row


def previous(cfg, cancel):
    """Use only the latest matching interruption for each distinct publisher."""
    if not cfg.resume or cfg.mode != "account" or not cfg.formats:
        return {}
    root = cfg.output.resolve()
    publisher=account_id(cfg.links[0]) if cfg.links else ""
    found={}
    accounted=set()
    dirs = [d for d in root.iterdir() if d.is_dir() and not d.is_symlink() and
            re.search(r"_\d{8}_\d{6}(?: \(\d+\))?$", d.name) and d.resolve().parent == root]
    for folder in sorted(dirs, key=lambda x: x.stat().st_mtime, reverse=True):
        if cancel.is_set():
            return {}
        path = folder / NAME
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size > 64 * 1024 * 1024:
                continue
            db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1)
            try:
                db.execute("PRAGMA trusted_schema = OFF")
                db.execute("PRAGMA query_only = ON")
                rows = db.execute("SELECT data FROM saved WHERE conditions=? LIMIT 20000", (profile(cfg),))
                good, seen = {}, set()
                accounts=set()
                for (content,) in rows:
                    if cancel.is_set():
                        return {}
                    try:
                        meta = json.loads(content)
                        row = Entry(**meta["row"])
                        period_owner=(account_id(row.url),row.account)
                        if not period_owner[0] or not row.account:
                            continue
                        if period_owner in accounted or (publisher and publisher!=period_owner[0]):
                            continue
                        if cfg.expected_account and cfg.expected_account!=row.account:
                            continue
                        accounts.add(period_owner)
                        item = Kept(folder, row, meta["fingerprints"])
                        item.check(cfg)
                        key = (*period_owner, key_for(row.published, row.title))
                        if key in seen:
                            good.pop(key, None)   # ambiguous publication, re-read both
                        else:
                            good[key] = item
                            seen.add(key)
                    except ERRORS:
                        continue
                found.update(good)
                accounted.update(accounts)
                if publisher and cfg.expected_account and (publisher,cfg.expected_account) in accounted:
                    break
            finally:
                db.close()
        except ERRORS:
            continue
    return found
