"""Document, geometry and screen/PNG renderer. No GUI event loop needed."""
import copy
from functools import lru_cache
import io
import json
import math
import os
from pathlib import Path
import tempfile
import uuid

from PIL import Image, ImageDraw, ImageFont

W, H = 1440, 900
NW, NH = 206, 84
KINDS = {
    "service": ("服务", "SERVICE", "#dff3eb", "#21664e"),
    "client": ("客户端", "CLIENT", "#e4effc", "#2e5e93"),
    "db": ("数据库", "STORE", "#fff0d8", "#885b21"),
}


def short_id():
    return uuid.uuid4().hex[:12]


def blank():
    return {"version": 1, "nodes": [], "edges": [], "ink": []}


def data_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "codex-drawboard"


def atomic_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def center(x, y):
    return (round(max(NW/2+2, min(W-NW/2-2, x))),
            round(max(NH/2+2, min(H-NH/2-2, y))))


def line_ends(a, b):
    dx, dy = b["x"]-a["x"], b["y"]-a["y"]
    t = 1 / max(abs(dx)/(NW/2), abs(dy)/(NH/2), 0.001)
    return (a["x"]+dx*t, a["y"]+dy*t), (b["x"]-dx*t, b["y"]-dy*t)


def distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy or 1)))
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)


class Board:
    def __init__(self, doc=None):
        self.doc = blank() if doc is None else doc
        self.past, self.future = [], []

    def remember(self):
        self.past = (self.past + [copy.deepcopy(self.doc)])[-50:]
        self.future.clear()

    def history(self, redo=False):
        src, dst = (self.future, self.past) if redo else (self.past, self.future)
        if not src:
            return False
        dst.append(self.doc)
        self.doc = src.pop()
        return True

    def find(self, item):
        return next((v for k in ("nodes", "edges", "ink") for v in self.doc[k] if v["id"] == item), None)

    def node_at(self, x, y):
        return next((n for n in reversed(self.doc["nodes"]) if
                     abs(x-n["x"]) <= NW/2 and abs(y-n["y"]) <= NH/2), None)

    def hit(self, x, y):
        node = self.node_at(x, y)
        if node:
            return node
        nodes = {n["id"]: n for n in self.doc["nodes"]}
        for e in reversed(self.doc["edges"]):
            a, b = line_ends(nodes[e["src"]], nodes[e["dst"]])
            if distance((x,y), a,b) < 12:
                return e
        for stroke in reversed(self.doc["ink"]):
            pts = stroke["points"]
            if any(distance((x,y), a,b) < 10 for a,b in zip(pts, pts[1:] or pts)):
                return stroke
        return None

    def add(self, kind, x, y):
        self.remember()
        x, y = center(x, y)
        base = KINDS[kind][0]
        names = {n["name"] for n in self.doc["nodes"]}
        number = 1
        while f"{base} {number}" in names:
            number += 1
        n = dict(id=short_id(), kind=kind, x=x, y=y, name=f"{base} {number}")
        self.doc["nodes"].append(n)
        return n["id"]

    def link(self, src, dst):
        if src == dst or any((e["src"],e["dst"]) == (src,dst) for e in self.doc["edges"]):
            return None
        self.remember()
        e = dict(id=short_id(), src=src, dst=dst, name="")
        self.doc["edges"].append(e)
        return e["id"]

    def remove(self, item):
        if not self.find(item):
            return
        self.remember()
        for k in ("nodes","edges","ink"):
            self.doc[k] = [v for v in self.doc[k] if item not in (v["id"],v.get("src"),v.get("dst"))]

    def description(self):
        nodes = self.doc["nodes"]
        by_id = {n["id"]: f'N{i}「{n["name"]}」' for i,n in enumerate(nodes,1)}
        lines = ["系统架构图", "组件："]
        lines += [f'- {by_id[n["id"]]}（{KINDS[n["kind"]][0]}）' for n in nodes] or ["- 无"]
        lines += ["有向连接："]
        lines += [f'- {by_id[e["src"]]} → {by_id[e["dst"]]}' + (f'：{e["name"]}' if e["name"] else "")
                  for e in self.doc["edges"]] or ["- 无"]
        lines.append(f'手绘：{len(self.doc["ink"])} 笔。布局与手绘细节见 PNG。')
        return "\n".join(lines)

    def save(self, path):
        atomic_write(path, json.dumps(self.doc,ensure_ascii=False).encode())


@lru_cache(maxsize=48)
def font(size, bold=False):
    path = Path("/usr/share/fonts/opentype/noto") / ("NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc")
    try:
        return ImageFont.truetype(str(path), size, index=2)
    except OSError:
        return ImageFont.truetype("DejaVuSans.ttf", size)


def render(doc, size=(W,H), selected=None, source=None, grid=False, empty_hint=False):
    w,h = size
    s = w/W
    im = Image.new("RGB",size,"#fafbf8")
    d = ImageDraw.Draw(im)
    def xy(x,y):
        return (round(x*s), round(y*s))
    def width(x):
        return max(1,round(x*s))
    def txt(x,y,value,px,color,bold=False,anchor="lm",max_width=None):
        f = font(max(8,width(px)),bold)
        if max_width and d.textlength(value,font=f) > max_width*s:
            while value and d.textlength(value+"…",font=f) > max_width*s:
                value = value[:-1]
            value += "…"
        d.text(xy(x,y),value,font=f,fill=color,anchor=anchor)
    if grid:
        for y in range(16,H,32):
            for x in range(16,W,32):
                d.point(xy(x,y),fill="#c8d5ce")
    nodes = {n["id"]:n for n in doc["nodes"]}
    for e in doc["edges"]:
        a,b = line_ends(nodes[e["src"]],nodes[e["dst"]])
        theta = math.atan2(b[1]-a[1],b[0]-a[0])
        color = "#078666" if e["id"] == selected else "#475e58"
        d.line([xy(*a),xy(*b)],fill=color,width=width(3))
        pts = [xy(*b)] + [xy(b[0]-16*math.cos(theta+q),b[1]-16*math.sin(theta+q)) for q in (-.48,.48)]
        d.polygon(pts,fill=color)
        if e["name"]:
            mx,my = (a[0]+b[0])/2,(a[1]+b[1])/2
            txt(mx,my-16,e["name"],18,color,True,"mm",250)
    for n in nodes.values():
        x,y = n["x"], n["y"]
        l,t,r,b = x-NW/2, y-NH/2, x+NW/2, y+NH/2
        _,tag,fill,color = KINDS[n["kind"]]
        if n["id"] in (selected,source):
            d.rounded_rectangle([xy(l-4,t-4),xy(r+4,b+4)],radius=width(15),outline="#078666",width=width(3))
        d.rounded_rectangle([xy(l,t),xy(r,b)], radius=width(11), fill=fill,outline=color,width=width(2))
        txt(l+16,t+21,tag,14,color,True)
        txt(l+16,t+55,n["name"],23,"#193932",True,max_width=NW-31)
    for k in doc["ink"]:
        pts = [xy(*p) for p in k["points"]]
        color = "#078666" if k["id"] == selected else "#344e60"
        if len(pts)>1:
            d.line(pts,fill=color,width=width(4),joint="curve")
        if pts:
            x,y=pts[-1];rad=width(2)
            d.ellipse((x-rad,y-rad,x+rad,y+rad),fill=color)
    if empty_hint and not any(doc[k] for k in ("nodes","edges","ink")):
        txt(W/2,H/2-26,"从第一个组件开始",33,"#61756c",True,"mm")
        txt(W/2,H/2+25,"选择左侧工具，点击画布放置组件，或用画笔自由勾勒。",20,"#73847c",False,"mm")
    return im


def png_bytes(doc):
    buf = io.BytesIO()
    render(doc).save(buf,format="PNG")
    return buf.getvalue()
