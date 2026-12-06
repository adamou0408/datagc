# datagc

MCP server，只提供一個工具：`scan(folder)` 找出一年沒被讀取也沒被寫入的檔案，回傳有編號的報告（路徑、大小、最後讀取時間、最後寫入時間、總計）。

**datagc 只產報告。** 它沒有任何刪除、移動、改名或修改檔案的功能，也不在磁碟上留下清單或紀錄檔；報告每次掃描重新產生。報告上的檔案要不要刪、怎麼刪，由你自己手動處理。

## 設定允許範圍

建立一個 TOML 設定檔，例如 `/etc/datagc.toml`：

```toml
# 可以掃描的資料夾（絕對路徑）。沒有設定時，所有掃描都拒絕。
allowed_folders = ["/data", "/var/log"]
```

- 允許範圍請寫實際路徑，不要寫捷徑（symlink）；捷徑一律不跟進。
- 設定檔位置用 `--config` 參數或環境變數 `DATAGC_CONFIG` 指定。
- 舊版設定檔裡的 `state_dir` 現在會被忽略；舊版留下的清單與 `reclaim.log`（預設在 `~/.local/state/datagc`）datagc 不再使用，要不要刪由你決定。

## 接上 MCP 客戶端（stdio）

安裝：`pip install .`（需要 Python 3.11 以上）。之後指令 `datagc` 即是 server。

Claude Desktop、Claude Code 或其他支援 stdio 的 MCP 客戶端，加入：

```json
{
  "mcpServers": {
    "datagc": {
      "command": "datagc",
      "args": ["--config", "/etc/datagc.toml"]
    }
  }
}
```

Claude Code 也可以用指令：`claude mcp add datagc -- datagc --config /etc/datagc.toml`。

不安裝直接執行：`PYTHONPATH=src python3 -m datagc.server --config /etc/datagc.toml`。

## Windows（例：D 槽試掃）

同一個 `scan` 可在 Windows 上執行（Python 3.11 以上，只用標準函式庫）。

設定檔，例如 `C:\datagc\datagc.toml`：

```toml
allowed_folders = ['D:\\']
```

- Windows 路徑請用單引號（TOML 字面字串，反斜線照字面）：`'D:\data'`。寫成雙引號 `"D:\data"` 時反斜線會被當成跳脫字元，啟動時會報「設定檔 … 不是有效的 TOML：…；Windows 路徑請用單引號…」；雙引號內要把反斜線寫成兩個（`"D:\\data"`）。
- 路徑可以寫 `D:\`、`D:\\`、`D:/`；大小寫不分，`/` 與 `\` 混用都會正規化成 `D:\...`。
- 請寫完整長檔名，不要寫 8.3 短檔名（如 `PROGRA~1`），也不要寫經過目錄連接的路徑（目錄連接一律當捷徑，不會進入）。
- 符號連結、目錄連接（junction）與其他重新導向點一律當捷徑：不進入、不列為候選，列在 `skipped`（`symlink_not_followed`）。
- 讀取時間是否可信看整台電腦的 DisableLastAccess：0、2 可信；1、3 不可信，所有檔案標「無法判斷」不列候選。讀不到這個設定也當不可信。查詢：`fsutil behavior query disablelastaccess`。

試掃步驟：

1. `pip install .`，在 PowerShell 確認 `fsutil behavior query disablelastaccess` 顯示 0 或 2（例：`DisableLastAccess = 2  (System Managed, Enabled)`）。
2. 選擇性：跑 Windows 真機測試 `python -m pytest -q tests/test_windows_real.py`（會在暫存資料夾建立檔案與目錄連接，不碰 D 槽）。
3. 在 MCP 客戶端設定 `"command": "datagc", "args": ["--config", "C:\\datagc\\datagc.toml"]`，重新啟動客戶端。
4. 對 AI 說「幫我看 D:\ 哪些可以清」：得到有編號的報告。看一下 `skipped` 與 `undeterminable` 是否合理。
5. 要刪報告上的檔案，請自己在檔案總管或指令列處理；對 AI 說「把第 1 項刪掉」不會有任何作用，datagc 沒有刪除功能。
