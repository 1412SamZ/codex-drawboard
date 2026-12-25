"""Small, bounded stdio client for the installed Codex app-server."""
import base64
import json
import queue
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


class BridgeError(Exception):
    pass


class Rpc:
    def __init__(self, command, env=None):
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env)
        self.seq = 0
        self.inbox = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.p.stdout:
                packet = json.loads(line)
                if "id" in packet and ("result" in packet or "error" in packet):
                    self.inbox.put(packet)
        except (OSError, ValueError):
            pass
        finally:
            self.inbox.put(None)

    def write(self, data):
        try:
            self.p.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
            self.p.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise BridgeError("Codex 连接已关闭") from exc

    def call(self, method, params, timeout=12):
        self.seq += 1
        self.write({"id": self.seq, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                packet = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise BridgeError("Codex 没有及时回执，请先检查目标会话队列") from None
            if packet is None:
                raise BridgeError("无法连接 Codex 本地服务")
            if packet["id"] != self.seq:
                continue
            if "error" in packet:
                raise BridgeError(str(packet["error"].get("message", "请求被拒绝"))[:300])
            return packet["result"]

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            try:
                self.p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.reader.join(timeout=1)
        self.p.stdout.close()


@contextmanager
def connection(command=None, env=None):
    # Only retry the handshake. Never replay a send after an ambiguous failure.
    commands = [command] if command else [
        ["node", str(Path(__file__).with_name("daemon-channel.js"))],
        ["codex", "app-server", "--listen", "stdio://"]]
    last = None
    for args in commands:
        try:
            rpc = Rpc(args, env)
        except OSError as exc:
            last = exc
            continue
        try:
            rpc.call("initialize", {"clientInfo": {"name": "codex_drawboard", "version": "1.0"},
                                    "capabilities": {"experimentalApi": True}}, timeout=6)
            rpc.write({"method": "initialized"})
        except (BridgeError, OSError) as exc:
            rpc.close()
            last = exc
            continue
        try:
            yield rpc
        finally:
            rpc.close()
        return
    raise BridgeError(f"未连接到 Codex：{last}")


def recent_threads():
    with connection() as rpc:
        rows = rpc.call("thread/list", {"limit": 60, "archived": False})["data"]
    return [(r["id"], (r.get("name") or r.get("preview") or "未命名会话").splitlines()[0][:52])
            for r in rows if r.get("canAcceptDirectInput") is not False]


def send_picture(rpc, target, message, png, receipt_id):
    thread_id = str(uuid.UUID(target))
    inputs = [{"type": "text", "text": message},
              {"type": "image", "url": "data:image/png;base64," + base64.b64encode(png).decode()}]
    result = rpc.call("thread/queue/add", {"threadId": thread_id, "input": inputs,
                      "clientUserMessageId": receipt_id}, timeout=20)["queuedSubmission"]
    if not result.get("id") or result.get("clientUserMessageId") != receipt_id:
        raise BridgeError("未得到匹配的入队回执，请检查会话后再试")
    return result["id"]


def deliver(target, message, png, receipt_id):
    with connection() as rpc:
        return send_picture(rpc, target, message, png, receipt_id)
