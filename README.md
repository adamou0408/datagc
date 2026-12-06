# datagc

MCP server，提供兩個工具：`scan(folder)` 找出一年沒被讀取也沒被寫入的檔案並產生有編號的清單；`reclaim(list_id, items)` 刪除清單中指名的項目（刪前逐項重新檢查）。

## 設定允許範圍

建立一個 TOML 設定檔，例如 `/etc/datagc.toml`：

```toml
# 可以掃描與刪除的資料夾（絕對路徑）。沒有設定時，所有掃描都拒絕。
allowed_folders = ["/data", "/var/log"]

# 清單（保存 30 天）與 reclaim 紀錄（reclaim.log，每次一行）的存放位置。
# 不寫時預設為 ~/.local/state/datagc
state_dir = "/var/lib/datagc"
```

- 允許範圍請寫實際路徑，不要寫捷徑（symlink）；捷徑一律不跟進。
- 設定檔位置用 `--config` 參數或環境變數 `DATAGC_CONFIG` 指定。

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

同一套 `scan`／`reclaim` 可在 Windows 上執行（Python 3.11 以上，只用標準函式庫）。

設定檔，例如 `C:\datagc\datagc.toml`：

```toml
allowed_folders = ['D:\\']
state_dir = 'C:\datagc\state'
```

- 路徑可以寫 `D:\`、`D:\\`、`D:/`；大小寫不分，`/` 與 `\` 混用都會正規化成 `D:\...`。
- 請寫完整長檔名，不要寫 8.3 短檔名（如 `PROGRA~1`），也不要寫經過目錄連接或 subst 的路徑；否則刪除時會因為「最終路徑不同」一律跳過。
- 符號連結、目錄連接（junction）與其他重新導向點一律當捷徑：不進入、不列為候選，列在 `skipped`（`symlink_not_followed`）。
- 讀取時間是否可信看整台電腦的 DisableLastAccess：0、2 可信；1、3 不可信，所有檔案標「無法判斷」不列候選。讀不到這個設定也當不可信。查詢：`fsutil behavior query disablelastaccess`。
- 刪除時以不跟隨重新導向點的控制代碼開檔，確認最終路徑仍是清單上的路徑、指紋（大小、寫入時間、檔案索引）沒變，再用同一個控制代碼刪除。唯讀檔與被其他程式鎖住的檔案回報 `failed`（`no_permission`／`in_use`），其他項照常處理。

試掃步驟：

1. `pip install .`，在 PowerShell 確認 `fsutil behavior query disablelastaccess` 顯示 0 或 2（例：`DisableLastAccess = 2  (System Managed, Enabled)`）。
2. 選擇性：跑 Windows 真機測試 `python -m pytest -q tests/test_windows_real.py`（會在暫存資料夾建立檔案與目錄連接，不碰 D 槽）。
3. 在 MCP 客戶端設定 `"command": "datagc", "args": ["--config", "C:\\datagc\\datagc.toml"]`，重新啟動客戶端。
4. 對 AI 說「幫我看 D:\ 哪些可以清」：只會列出清單，不刪任何檔案。先看 `skipped` 與 `undeterminable` 是否合理。
5. 確定要刪時再說「刪掉清單 <清單編號> 的第 1、2 項」；結果記在 `state_dir` 的 `reclaim.log`。
