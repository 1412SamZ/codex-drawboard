#!/usr/bin/python3
import hashlib
import json
import math
import os
import threading
import uuid

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from board import Board, H, W, KINDS, atomic_write, center, data_dir, png_bytes, render, short_id
import bridge


TOOLS = {
    "select": ("选择 / 移动", "拖动组件可移动它；双击组件或连线可命名。", "input-mouse-symbolic"),
    "client": ("客户端", "点击画布放置客户端。双击组件可命名。", "computer-symbolic"),
    "service": ("服务", "点击画布放置服务。双击组件可命名。", "applications-system-symbolic"),
    "db": ("数据库", "点击画布放置数据库。双击组件可命名。", "drive-harddisk-symbolic"),
    "edge": ("有向连线", "先点起点组件，再点终点组件。", "go-next-symbolic"),
    "pen": ("自由画笔", "按住鼠标左键拖动即可绘制，松开结束一笔。", "document-edit-symbolic"),
}
CSS = b"""
window, .base { background: #f1f4ef; color: #183b31; }
.head, .dock { background: #ffffff; }
.head { border-bottom: 1px solid #d3ded6; }
.dock { border-top: 1px solid #d3ded6; }
.title { font-weight: 800; font-size: 21px; color: #163d31; }
.eyebrow { font-weight: 700; font-size: 11px; letter-spacing: 1px; color: #527567; }
.muted { color: #52695e; font-size: 13px; }
.paper { background: #e0e7de; }
.tool, .quiet, .go { background-image: none; box-shadow: none; text-shadow: none;
  border-radius: 7px; padding: 7px 10px; color: #254638; }
.tool { background-color: transparent; border: 1px solid transparent; }
.tool:checked { background-color: #d2e9dd; border: 1px solid #71ac94; color: #114e38; }
.tool:hover,.quiet:hover { background-color: #dfebe4; }
.quiet { background-color: #f6f8f5; border: 1px solid #d2ded5; }
.go { background-color: #196247; border: 1px solid #134c37; color: white; font-weight: bold; }
.go:hover { background-color: #207653; }
.go:disabled { background-color: #899e91; color: #eef3ef; }
.status { color: #254c3a; font-size: 13px; }
"""


def styled(w, name):
    w.get_style_context().add_class(name)
    return w


def label(text, cls=None):
    w = Gtk.Label(label=text, xalign=0)
    return styled(w,cls) if cls else w


def row(gap=8, vertical=False):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=gap)


def inset(widget, h, v):
    widget.set_margin_start(h)
    widget.set_margin_end(h)
    widget.set_margin_top(v)
    widget.set_margin_bottom(v)
    return widget


def button(title, callback, css="quiet", tip=None):
    b = styled(Gtk.Button.new_with_label(title),css)
    b.connect("clicked",lambda *_: callback())
    if tip:
        b.set_tooltip_text(tip)
    return b


class FlexibleImage(Gtk.Image):
    def do_get_preferred_width(self):
        return 1,1

    def do_get_preferred_height(self):
        return 1,1


class Window(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="架构绘图板 · Codex")
        self.set_default_size(1160, 800)
        self.set_size_request(780,545)
        self.set_icon_name("applications-graphics")
        self.draft = data_dir()/"draft.json"
        self.board = Board()
        opening = "本地画布 · 仅在点击发送时投递"
        if self.draft.is_file():
            try:
                doc = json.loads(self.draft.read_bytes())
                if doc.get("version") != 1:
                    raise ValueError("不兼容的版本")
                png_bytes(doc)  # Reject a malformed draft before allowing edits.
                self.board = Board(doc)
                opening = "已恢复上次的本地草稿"
            except (ValueError, TypeError, AttributeError, IndexError, KeyError, OSError):
                self.draft = self.draft.with_name("recovered-"+short_id()+".json")
                opening = "旧草稿无法读取，已保留原文件；新草稿将另存"
        self.tool = "select"
        self.selected = self.source = self.gesture = None
        self.zoom, self.ox, self.oy = 1,0,0
        self.repaint_source = 0
        self.loading = self.sending = self.closed = False
        self.last_ticket = None
        self.requested_thread = os.environ.get("CODEX_THREAD_ID","")
        root = row(0,True)
        self.add(root)
        headwrap = styled(row(),"head")
        root.pack_start(headwrap,False,False,0)
        head = inset(row(16),20,11)
        headwrap.pack_start(head,True,True,0)
        titles = row(0,True)
        titles.pack_start(label("DRAWBOARD   /   CODEX","eyebrow"),False,False,0)
        titles.pack_start(label("架构绘图板","title"),False,False,0)
        head.pack_start(titles,True,True,0)
        self.counts = label("","muted")
        head.pack_start(self.counts,False,False,0)
        self.undo_btn = button("撤销",lambda: self.history(False),tip="Ctrl+Z")
        self.redo_btn = button("重做",lambda: self.history(True),tip="Ctrl+Shift+Z")
        for b in (self.undo_btn,self.redo_btn):
            head.pack_start(b,False,False,0)
        main = row(0)
        root.pack_start(main,True,True,0)
        side = inset(row(5,True),12,14)
        main.pack_start(side,False,False,0)
        side.pack_start(label("绘图工具","eyebrow"),False,False,4)
        self.tool_buttons = {}
        group = None
        for key,(title,hint,icon) in TOOLS.items():
            b = Gtk.RadioButton.new_from_widget(group)
            group = group or b
            b.set_mode(False)
            inner = row(8)
            inner.pack_start(Gtk.Image.new_from_icon_name(icon,Gtk.IconSize.MENU),False,False,0)
            inner.pack_start(label(title),False,False,0)
            b.add(inner)
            styled(b,"tool")
            b.set_tooltip_text(hint)
            self.tool_buttons[key] = b
            side.pack_start(b,False,False,0)
            b.connect("toggled",self.change_tool,key)
        side.pack_start(Gtk.Separator(),False,False,7)
        self.rename_btn = button("命名",self.rename,tip="双击组件或连线，也可按 F2")
        self.del_btn = button("删除选中",self.remove,tip="Delete")
        for b in (self.rename_btn,self.del_btn):
            side.pack_start(b,False,False,0)
        side.pack_end(button("清空画布",self.clear),False,False,0)
        canvaswrap = row(0,True)
        main.pack_start(canvaswrap,True,True,0)
        self.pad = styled(Gtk.EventBox(),"paper")
        self.pad.set_can_focus(True)
        self.pad.add_events(Gdk.EventMask.BUTTON_PRESS_MASK|Gdk.EventMask.BUTTON_RELEASE_MASK|
                            Gdk.EventMask.POINTER_MOTION_MASK)
        self.image = FlexibleImage()
        self.pad.add(self.image)
        canvaswrap.pack_start(self.pad,True,True,0)
        self.hint = inset(label(TOOLS[self.tool][1],"muted"),12,5)
        canvaswrap.pack_start(self.hint,False,False,0)
        for event,fn in [("button-press-event",self.press),("button-release-event",self.release),
                         ("motion-notify-event",self.motion)]:
            self.pad.connect(event,fn)
        self.last_size = None
        self.pad.connect("size-allocate",self.resize_canvas)
        dockwrap = styled(row(),"dock")
        root.pack_end(dockwrap,False,False,0)
        dock = inset(row(6,True),16,9)
        dockwrap.pack_start(dock,True,True,0)
        controls = row()
        dock.pack_start(controls,False,False,0)
        controls.pack_start(label("目标会话","eyebrow"),False,False,0)
        self.targets = Gtk.ComboBoxText()
        self.targets.append("","选择一个本地 Codex 会话…")
        self.targets.set_active(0)
        self.targets.set_hexpand(True)
        for cell in self.targets.get_cells():
            cell.set_property("ellipsize",Pango.EllipsizeMode.END)
            cell.set_property("width-chars",22)
        controls.pack_start(self.targets,True,True,0)
        controls.pack_start(button("刷新",self.refresh),False,False,0)
        controls.pack_start(button("填 ID",self.manual_target,tip="粘贴目标会话的 UUID"),False,False,0)
        self.copy_btn = button("仅复制",lambda: self.transfer(False),tip="复制说明和本机 PNG 路径，不发送")
        controls.pack_start(self.copy_btn,False,False,0)
        self.send_btn = button("复制并发送",lambda: self.transfer(True),"go","向所选会话提交 PNG 图片和结构说明")
        controls.pack_start(self.send_btn,False,False,0)
        self.status = label(opening,"status")
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        dock.pack_start(self.status,False,False,0)
        self.connect("key-press-event",self.key)
        self.connect("delete-event",self.before_close)
        self.connect("destroy",lambda *_: setattr(self,"closed",True))
        self.repaint()
        self.refresh()

    def say(self,text):
        self.status.set_text(text)
        self.status.set_tooltip_text(text)

    def background(self,work,done):
        def run():
            try:
                result,err = work(),None
            except Exception as exc:
                result,err = None,str(exc)
            def finish():
                if not self.closed:
                    done(result,err)
                return False
            GLib.idle_add(finish)
        threading.Thread(target=run,daemon=True).start()

    def refresh(self):
        if self.loading:
            return
        self.loading = True
        def done(items,err):
            self.loading = False
            if err:
                self.say("会话列表读取失败，可填 ID 或仅复制。"+err)
                return
            old,old_label = self.targets.get_active_id(),self.targets.get_active_text()
            self.targets.remove_all()
            self.targets.append("","选择一个本地 Codex 会话…")
            for tid,title in items:
                self.targets.append(tid, title+"  ·  "+tid[:8]+"…"+tid[-6:])
            if old and old not in {v[0] for v in items}:
                self.targets.append(old,old_label)
            self.targets.set_active(0)
            if old or self.requested_thread:
                self.targets.set_active_id(old or self.requested_thread)
            self.requested_thread = ""
        self.background(bridge.recent_threads,done)

    def ask(self,title,default,placeholder,max_len=160):
        dialog = Gtk.Dialog(title=title,transient_for=self,modal=True,destroy_with_parent=True)
        dialog.add_button("取消",Gtk.ResponseType.CANCEL)
        dialog.add_button("确定",Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_max_length(max_len)
        entry.set_width_chars(42)
        entry.set_text(default)
        entry.select_region(0,-1)
        entry.set_placeholder_text(placeholder)
        entry.set_activates_default(True)
        dialog.get_content_area().add(inset(entry,16,16))
        dialog.show_all()
        response = dialog.run()
        value = entry.get_text().strip()
        dialog.destroy()
        return value if response == Gtk.ResponseType.OK else None

    def manual_target(self):
        value = self.ask("指定目标 Codex 会话","","输入会话 UUID")
        if value is None:
            return
        try:
            tid = str(uuid.UUID(value))
        except ValueError:
            self.say("会话 ID 格式不正确，请粘贴完整的 UUID。")
            return
        if not self.targets.set_active_id(tid):
            self.targets.append(tid,tid)
            self.targets.set_active_id(tid)

    def repaint(self):
        if not self.repaint_source and not self.closed:
            self.repaint_source = GLib.idle_add(self.paint)

    def resize_canvas(self,_pad,alloc):
        size = (alloc.width,alloc.height)
        if size != self.last_size:
            self.last_size = size
            self.repaint()

    def paint(self):
        self.repaint_source = 0
        if self.closed:
            return False
        a = self.pad.get_allocation()
        scale = min(a.width/W,a.height/H)
        w,h = max(1,round(W*scale)),max(1,round(H*scale))
        self.zoom, self.ox, self.oy = w/W,(a.width-w)//2,(a.height-h)//2
        im = render(self.board.doc,(w,h),self.selected,self.source,True,True)
        pix = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(im.tobytes()),
              GdkPixbuf.Colorspace.RGB,False,8,w,h,w*3)
        self.image.set_from_pixbuf(pix)
        d = self.board.doc
        self.counts.set_text(f'{len(d["nodes"])} 组件  /  {len(d["edges"])} 连线  /  {len(d["ink"])} 笔')
        self.undo_btn.set_sensitive(bool(self.board.past))
        self.redo_btn.set_sensitive(bool(self.board.future))
        item = self.board.find(self.selected)
        self.del_btn.set_sensitive(item is not None)
        self.rename_btn.set_sensitive(item is not None and "name" in item)
        return False

    def coords(self,event,clamp=False):
        x,y=(event.x-self.ox)/self.zoom,(event.y-self.oy)/self.zoom
        if not clamp and not (0<=x<=W and 0<=y<=H):
            return None
        return round(max(2,min(W-2,x))),round(max(2,min(H-2,y)))

    def changed(self):
        try:
            self.board.save(self.draft)
        except OSError as exc:
            self.say("本地草稿保存失败："+str(exc))
        self.repaint()

    def change_tool(self,b,key):
        if not b.get_active():
            return
        self.tool,self.source,self.gesture = key,None,None
        self.hint.set_text(TOOLS[key][1])
        self.repaint()

    def press(self,widget,event):
        if event.button != 1:
            return False
        widget.grab_focus()
        p = self.coords(event)
        if p is None:
            return True
        item = self.board.hit(*p)
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
            if self.tool=="select":
                self.gesture = None
                self.selected = item["id"] if item else None
                self.rename()
            return True
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return True
        if self.tool in KINDS:
            self.selected = self.board.add(self.tool,*p)
            self.tool_buttons["select"].set_active(True)
            self.changed()
        elif self.tool=="select":
            self.selected = item["id"] if item else None
            self.gesture = None
            if item and "kind" in item:
                self.gesture = dict(kind="move",dx=p[0]-item["x"],dy=p[1]-item["y"],started=False)
        elif self.tool=="edge":
            node = self.board.node_at(*p)
            if not node:
                self.say("请点击组件；Esc 可取消连线。")
            elif not self.source:
                self.source = node["id"]
                self.hint.set_text("起点："+node["name"]+"  →  现在点击终点组件。")
            else:
                eid = self.board.link(self.source,node["id"])
                self.source = None
                self.hint.set_text(TOOLS["edge"][1])
                if eid:
                    self.selected = eid
                    self.changed()
                else:
                    self.say("未添加：不能连接自身或重复添加同向连线。")
        elif self.tool=="pen":
            self.board.remember()
            stroke = {"id":short_id(),"points":[p]}
            self.board.doc["ink"].append(stroke)
            self.selected = None
            self.gesture = dict(kind="ink",stroke=stroke)
        self.repaint()
        return True

    def motion(self,widget,event):
        if not self.gesture:
            return False
        g = self.gesture
        p = self.coords(event,True)
        if g["kind"] == "ink":
            pts = g["stroke"]["points"]
            if math.dist(pts[-1],p)>=2:
                pts.append(p)
        else:
            item = self.board.find(self.selected)
            if not item:
                return False
            x,y = center(p[0]-g["dx"],p[1]-g["dy"])
            if (x,y)!=(item["x"],item["y"]):
                if not g["started"]:
                    self.board.remember()
                    g["started"] = True
                item["x"],item["y"] = x,y
        self.repaint()
        return True

    def release(self,widget,event):
        if event.button==1 and self.gesture:
            self.motion(widget,event)
            self.gesture = None
            self.changed()
        return True

    def reset_selection(self):
        self.source = self.selected = self.gesture = None
        self.hint.set_text(TOOLS[self.tool][1])

    def history(self,redo):
        if self.board.history(redo):
            self.reset_selection()
            self.changed()

    def rename(self):
        item = self.board.find(self.selected)
        if not item or "name" not in item:
            return
        value = self.ask("组件名称" if "kind" in item else "连线说明",item["name"],"名称或协议，如 HTTPS")
        if value is None or value==item["name"] or (not value and "kind" in item):
            return
        self.board.remember()
        item["name"]=value
        self.changed()

    def remove(self):
        self.board.remove(self.selected)
        self.reset_selection()
        self.changed()

    def clear(self):
        if not self.nonempty():
            return
        dialog = Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,
                   buttons=Gtk.ButtonsType.OK_CANCEL,text="清空当前画布？可以撤销。")
        response = dialog.run()
        dialog.destroy()
        if response==Gtk.ResponseType.OK:
            self.board.remember()
            self.board.doc = Board().doc
            self.reset_selection()
            self.changed()

    def key(self,widget,event):
        key = Gdk.keyval_name(event.keyval) or ""
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if key.lower() in ("z","y"):
                self.history(key.lower()=="y" or bool(event.state & Gdk.ModifierType.SHIFT_MASK))
                return True
        if key=="Escape":
            self.tool_buttons["select"].set_active(True)
            self.reset_selection()
            self.repaint()
            return True
        if self.pad.is_focus() and key in ("Delete","BackSpace","F2"):
            self.rename() if key=="F2" else self.remove()
            return True
        return False

    def nonempty(self):
        return any(self.board.doc[k] for k in ("nodes","edges","ink"))

    def transfer(self,send):
        if send and self.sending:
            return
        if not self.nonempty():
            self.say("画布还是空的。先放置组件，或画一笔，再复制。")
            return
        target = self.targets.get_active_id()
        if send and not target:
            self.say("请选择目标会话或填写 UUID。只需剪贴板时点「仅复制」。")
            return
        try:
            png = png_bytes(self.board.doc)
            digest = hashlib.sha256(png).hexdigest()
            path = data_dir()/"snapshots"/(digest+".png")
            if not path.is_file():
                atomic_write(path,png)
            desc = self.board.description()
            clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            clip.set_text(desc+"\nPNG（本机）："+str(path),-1)
            clip.store()
        except Exception as exc:
            self.say(f"导出或复制失败，未发送：{exc}")
            return
        if not send:
            self.say("已复制图的说明和 PNG 本机路径，未发送到会话。")
            return
        target_title = self.targets.get_active_text()
        # Reuse the client ID only for a retry of the same uncertain submission.
        ident = (target,desc,digest)
        if not self.last_ticket or self.last_ticket[0]!=ident:
            self.last_ticket = (ident,str(uuid.uuid4()))
        ticket = self.last_ticket[1]
        self.sending = True
        self.send_btn.set_sensitive(False)
        self.say("已复制。正在向 "+target[:8]+"… 投递图文…")
        def done(receipt,err):
            self.sending = False
            self.send_btn.set_sensitive(True)
            if err:
                self.say("已复制，未确认入队："+err+"。请先检查目标会话，也可以手动粘贴。")
            else:
                self.last_ticket = None
                self.say(f"已复制 · Codex 已接收图文入队：{target_title}（回执 {receipt[-8:]}）")
        self.background(lambda: bridge.deliver(target,desc,png,ticket),done)

    def before_close(self,*_):
        if self.sending:
            self.say("正在等待 Codex 回执，请稍后再关闭。")
            return True
        if self.gesture:
            self.changed()
        return False


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="local.codex.Drawboard",flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        window = self.get_active_window()
        if not window:
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),provider,
                                                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window = Window(self)
            window.show_all()
        window.present()


if __name__ == "__main__":
    import sys
    raise SystemExit(App().run(sys.argv))
