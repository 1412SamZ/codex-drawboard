"""Real GTK/XTest + real offline Codex queues. Requires a dedicated nested X display."""
import base64
import contextlib
import ctypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import app
from app import Gdk, Gio, GLib, Gtk
from board import Board, png_bytes
import bridge


def spin(check=lambda:True,timeout=8):
    end = time.monotonic()+timeout
    while True:
        for _ in range(15):
            GLib.MainContext.default().iteration(False)
        if check():
            return
        if time.monotonic()>end:
            raise AssertionError("timed out waiting for GUI condition")
        time.sleep(.012)


class Mouse:
    def __init__(self,w):
        self.w = w
        self.x = ctypes.CDLL("libX11.so.6")
        self.xt = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))
        assert self.display.value

    def pulse(self):
        self.x.XSync(self.display,False)
        time.sleep(.02)
        spin()

    def move(self,widget,x,y):
        a,b = widget.translate_coordinates(self.w,x,y)
        _,left,top = self.w.get_window().get_origin()
        self.xt.XTestFakeMotionEvent(self.display,0,round(left+a),round(top+b),0)
        self.pulse()

    def toggle(self,down):
        self.xt.XTestFakeButtonEvent(self.display,1,down,0)
        self.pulse()

    def click(self,widget):
        a = widget.get_allocation()
        self.move(widget,a.width//2,a.height//2)
        self.toggle(True)
        self.toggle(False)

    def board(self,x,y):
        self.move(self.w.pad,round(self.w.ox+x*self.w.zoom),round(self.w.oy+y*self.w.zoom))

    def point(self,x,y):
        self.board(x,y)
        self.toggle(True)
        self.toggle(False)

    def drag(self,start,end):
        self.board(*start)
        self.toggle(True)
        self.board(*end)
        self.toggle(False)


@unittest.skipUnless(os.environ.get("DRAWBOARD_TEST_DISPLAY")==os.environ.get("DISPLAY")
                     and os.environ.get("DRAWBOARD_TEST_DISPLAY") and os.environ.get("GDK_BACKEND")=="x11",
                     "use a dedicated test display, never the user's clipboard")
class LocalDelivery(unittest.TestCase):
    def test_mouse_to_selected_codex_queue(self):
        with tempfile.TemporaryDirectory(prefix="drawboard-e2e-") as d, contextlib.ExitStack() as stack:
            env = {"CODEX_HOME":d+"/codex","CODEX_SQLITE_HOME":d+"/db","XDG_DATA_HOME":d+"/data",
                   "OPENAI_BASE_URL":"http://127.0.0.1:1/v1","CODEX_THREAD_ID":""}
            for key in ("CODEX_HOME","CODEX_SQLITE_HOME","XDG_DATA_HOME"):
                Path(env[key]).mkdir(mode=0o700)
            stack.enter_context(patch.dict(os.environ,env))
            # Seed sessions in a separate process, not loaded on the receiver.
            with bridge.connection(["codex","app-server","--listen","stdio://"]) as r:
                ids = []
                for name in ("画板测试收件箱","不得投递到这里"):
                    t=r.call("thread/start",{"cwd":d,"sandbox":"read-only","approvalPolicy":"never"})["thread"]["id"]
                    r.call("thread/name/set",{"threadId":t,"name":name})
                    ids.append(t)
            sock = Path(env["CODEX_HOME"])/"app-server-control/app-server-control.sock"
            sock.parent.mkdir(mode=0o700)
            server = subprocess.Popen(["codex","app-server","--listen","unix://"+str(sock)],
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            def shutdown():
                server.terminate()
                try:
                    server.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
            stack.callback(shutdown)
            spin(sock.is_socket)
            # Check the live transport explicitly; UI calls now use the same path
            # as the desktop launcher, with only its per-user root isolated.
            with bridge.connection(["node",str(Path(__file__).with_name("daemon-channel.js"))]) as r:
                self.assertEqual(r.call("thread/queue/list",{"threadId":ids[0]})["data"],[])
            gapp = Gtk.Application(application_id=None,flags=Gio.ApplicationFlags.NON_UNIQUE)
            gapp.register(None)
            w = app.Window(gapp)
            stack.callback(w.destroy)
            css=Gtk.CssProvider()
            css.load_from_data(app.CSS)
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            w.show_all()
            spin(lambda: not w.loading and w.zoom>0.1 and w.pad.get_mapped())
            m = Mouse(w)
            stack.callback(lambda:m.x.XCloseDisplay(m.display))
            m.click(w.send_btn)
            self.assertIn("空的",w.status.get_text())
            for tool,x,y in (("client",290,265),("service",930,365)):
                m.click(w.tool_buttons[tool])
                m.point(x,y)
            self.assertEqual(len(w.board.doc["nodes"]),2)
            n1,n2 = w.board.doc["nodes"]
            self.assertEqual(n2["kind"],"service")
            def fill_dialog():
                dlg = next((v for v in Gtk.Window.list_toplevels() if isinstance(v,Gtk.Dialog)),None)
                if not dlg:
                    return True
                dlg.get_content_area().get_children()[0].set_text("订单 API")
                dlg.response(Gtk.ResponseType.OK)
                return False
            GLib.timeout_add(55,fill_dialog)
            m.click(w.rename_btn)
            self.assertEqual(n2["name"],"订单 API")
            m.click(w.tool_buttons["edge"])
            m.point(290,265)
            m.point(930,365)
            self.assertEqual([(e["src"],e["dst"]) for e in w.board.doc["edges"]],[(n1["id"],n2["id"])])
            m.click(w.tool_buttons["select"])
            m.drag((930,365),(900,460))
            self.assertAlmostEqual(n2["y"],460,delta=3)
            m.click(w.tool_buttons["pen"])
            m.drag((420,540),(620,570))
            self.assertEqual(len(w.board.doc["ink"]),1)
            self.assertGreaterEqual(len(w.board.doc["ink"][0]["points"]),2)
            m.click(w.undo_btn)
            self.assertEqual(len(w.board.doc["ink"]),0)
            m.click(w.redo_btn)
            self.assertEqual(len(w.board.doc["ink"]),1)
            self.assertEqual(Board(json.loads(w.draft.read_bytes())).description(),w.board.description())
            # GUI won't submit without a user-selected target.
            w.targets.set_active(0)
            m.click(w.send_btn)
            self.assertIn("请选择",w.status.get_text())
            m.click(w.copy_btn)
            self.assertIn("未发送到会话",w.status.get_text())
            with bridge.connection() as r:
                self.assertTrue(all(not r.call("thread/queue/list",{"threadId":tid})["data"] for tid in ids))
            # Set the explicit UUID, as in the UI's manual-ID mode.
            if not w.targets.set_active_id(ids[0]):
                w.targets.append(ids[0], "画板测试收件箱")
                w.targets.set_active_id(ids[0])
            m.click(w.send_btn)
            spin(lambda:not w.sending)
            self.assertIn("Codex 已接收图文入队",w.status.get_text())
            text=Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
            self.assertIn("N1「客户端 1」 → N2「订单 API」",text)
            png=Path(text.split("PNG（本机）：")[1]).read_bytes()
            self.assertEqual(png,png_bytes(w.board.doc))
            with bridge.connection() as r:
                got=r.call("thread/queue/list",{"threadId":ids[0]})["data"]
                self.assertEqual(len(got),1)
                self.assertIn(got[0]["id"][-8:],w.status.get_text())
                self.assertEqual(got[0]["input"][0]["text"],w.board.description())
                image=got[0]["input"][1]
                self.assertEqual(image["type"],"image")
                self.assertEqual(base64.b64decode(image["url"].split(",",1)[1]),png)
                self.assertEqual(r.call("thread/queue/list",{"threadId":ids[1]})["data"],[])
            if os.environ.get("DRAWBOARD_TEST_SCREENSHOT"):
                elapsed = time.monotonic()
                spin(lambda:time.monotonic()-elapsed>.25)
                screen=Gdk.pixbuf_get_from_window(w.get_window(),0,0,*w.get_size())
                screen.savev(os.environ["DRAWBOARD_TEST_SCREENSHOT"],"png",[],[])
            bogus=str(uuid.uuid4())
            w.targets.append(bogus,bogus)
            w.targets.set_active_id(bogus)
            m.click(w.send_btn)
            spin(lambda:not w.sending)
            self.assertIn("未确认入队",w.status.get_text())
            self.assertEqual(png,png_bytes(w.board.doc))


if __name__=="__main__":
    unittest.main()
