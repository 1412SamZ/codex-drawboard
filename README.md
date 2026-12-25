# 架构绘图板 · Codex Drawboard

在 Linux 桌面运行的本地绘图板：用鼠标画架构图，选定 Codex 会话后，一键发送图文，无需切换到终端粘贴。

## 快速启动

获取代码后进入仓库目录。Ubuntu/Debian 示例依赖：

```sh
sudo apt install python3-gi gir1.2-gtk-3.0 python3-pil fonts-noto-cjk nodejs node-ws
```

另需安装并登录 Codex CLI（本项目验证过 0.180.0）。启动绘图板：

```sh
/usr/bin/python3 app.py
```

![绘图板界面与测试会话的入队回执](preview.png)

## 使用方法

1. 点左侧「客户端」「服务」或「数据库」，再点画布放置。放置后自动回到选择工具，可以直接拖动；双击可改名。要画框线以外的东西，用「自由画笔」按住鼠标拖动。
2. 用「有向连线」依次点起点、终点。箭头在终点，移动组件时连线随动。选中连线也可以命名（如 HTTPS）。支持撤销、重做和删除。
3. 在底部按标题选择**已有的本机 Codex 会话**；列表显示最近最多 60 个会话，会话较旧可以「填 ID」。从带有 `CODEX_THREAD_ID` 的环境启动时，若列表包含该 ID，会预选这个会话。发送前请核对目标。
4. 点 **复制并发送**：完整的 PNG 作为图片附件，另附可读的组件、连接方向和连线标签；剪贴板同时获得文字说明和本机 PNG 路径。无需到终端手动粘贴。界面收到 Codex 入队回执才显示「已接收图文入队」。忙碌的会话可能稍后处理；关闭的会话可用 `codex resume <会话UUID>` 打开查看。入队并不表示模型已回复。

「仅复制」不向任何会话投递。无网络或 Codex 无法连接时仍能画图和复制。回执不确定时先检查会话队列，避免重复发送。

草稿自动保存在 `$XDG_DATA_HOME/codex-drawboard/draft.json`（默认 `~/.local/share/codex-drawboard/`）。复制时，生成供本机手动粘贴的 PNG 快照，位于同目录的 `snapshots/`。快照不会随下一次修改被覆盖；图文投递不依赖接收端读取快照路径。

## 环境与验证

本机 Linux、Python 3、GTK 3 (PyGObject)、Pillow、Noto CJK；Codex CLI 0.180.0 提供实验性 `thread/queue/add`。通过 Node.js 和系统的 `ws` 包连接本机共享 Codex 服务的 Unix 套接字；若未运行共享服务则使用本地 stdio 接口。不需要开 HTTP 端口、不读取登录凭据，不直接改写 Codex 数据库。测试过的是本机队列，不是 Codex Cloud。

```sh
/usr/bin/python3 -m unittest -v test_board
```

端到端测试需要专用 X11 显示（例如在未占用的编号上启动 Xephyr），不要使用个人桌面的显示编号。测试使用临时 Codex 家目录启动未加载的测试会话，不向现有会话发消息：

```sh
DISPLAY=:97 GDK_BACKEND=x11 DRAWBOARD_TEST_DISPLAY=:97 /usr/bin/python3 -m unittest -v test_delivery
```

集成测试从隔离的目标会话回读图文，核对 PNG 与画板导出一致，并检查另一个会话没有收到消息。
