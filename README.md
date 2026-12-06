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
