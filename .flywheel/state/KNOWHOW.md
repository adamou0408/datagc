# KNOWHOW：這個專案學到的事

> 動手解決問題之前先搜尋這裡。解決之後，把下次用得到的寫回來。
> 一則最多三行：情況 → 做法 → 來源。來源寫任務編號，或「人：<姓名> <日期>」。
> 同一件事第二次發生就記在這裡；第三次發生，交給 `retro` 變成腳本、檢查或 skill。

## 怎麼執行（建置、測試、啟動、部署）

- 

## 踩過的坑

- 環境裝的 `mcp` 是 2.x：`from mcp.server.fastmcp import FastMCP` 會失敗，改用 `from mcp.server.mcpserver import MCPServer`；測試可用 `mcp.Client(server_instance)` 在同一行程連線，`StdioServerParameters` 起子行程。→ T-001
- 這個環境以 root 執行，chmod 擋不住讀寫；權限情境用 `tests/fakes.py` 的 `FakeSource` 模擬，不要用真檔案。讀取時間可用 `os.utime(ns=(atime, mtime))` 設定。→ T-001

- Windows 相依的邏輯在 Linux 上測：路徑用 `datagc.paths.WINDOWS`（ntpath，不分大小寫）、Win32 刪除流程注入假的 api（`tests/test_windows.py` 的 `FakeWinApi`）、`_lstat` 覆寫模擬重新導向點；真機測試在 `tests/test_windows_real.py`（skipif 非 win32）。→ T-002
- Windows 上 `DirEntry.stat()` 的 st_ino／st_dev 永遠是 0，要指紋必須用 `os.lstat`；os.stat 的序號／識別碼可能比 GetFileInformationByHandle 寬，比對前取低 32／64 位元（`windows_file_id`）。→ T-002
- ctypes.wintypes 在 Linux 上 DWORD 是 8 位元組，結構大小與 Windows 不同；在 Linux 只能驗證程式能建立，不能驗證位元組佈局。→ T-002

## 這個專案的慣例（人教的優先）

- 

## 重複出現的事（次數）

| 事情 | 次數 | 下一步 |
| --- | --- | --- |

- 2026-12-06 在 Claude Code 中安裝要加 `--target claude`（預設 auto 在空 repo 會判成 generic，不會裝 skill 與 hook）。

- 2026-12-06 雲端 session 同時掛 flywheel 與 datagc 兩個 repo 時，resume 會先讀到 flywheel 的 STATE 而接錯專案。開場先確認使用者要的是哪個 repo（標題 datagc main → datagc）。

## 這裡的做法與定義

- 「舊檔」＝一年（365 天）沒被讀取過的檔案；看最後讀取時間，不是最後修改時間。→ 掃描候選以此為準。→ 人：adam 2026-12-06
- 讀取時間不可靠（機器不記錄讀取時間）時，不改用修改時間推測；該檔不列候選，標「無法判斷」。→ 人：adam 2026-12-06
- adam 於 2026-12-06 完成上手練習 1～6。→ 人：adam 2026-12-06
- 最近一年有被寫入的檔案（例如持續寫入的 log）不算舊檔，即使一年沒被讀。→ 人：adam 2026-12-06
- 換線或接手後，datagc 只留一個「datagc main」對話；其他 datagc 對話在確認內容都已推上分支後封存（與 switch skill「不封存」不同，以使用者為準）。→ 人：adam 2026-12-06

- 在 Windows 上用 POSIX 規則的來源（LocalFolderSource 或繼承它的測試替身）時，posixpath.abspath 把 `C:\...` 當相對路徑接在目前目錄後，逐段 lstat 全失敗＝沒檢查捷徑。測試替身要跨平台就設 `paths = NATIVE`，比對路徑一律用 `paths.key`。→ T-003
- 測試寫 TOML 設定檔時路徑用單引號字面字串、`write_text(..., encoding="utf-8")`；雙引號裡的 `C:\Users` 會被當 `\U` 跳脫。Linux 路徑規則的設定檔測試要明寫 `rules=POSIX`。→ T-003
- Windows 真機測試用 `_winapi.CreateJunction(target, link)` 建目錄連接（不需特殊權限）；符號連結需要特殊權限（WinError 1314），不要在測試裡用 os.symlink。→ T-003

- 「程式不能刪檔」用 `tests/test_read_only.py` 的 `violations()` 靜態檢查 src/（語法樹抓 unlink／rename／mkdir／open 寫入模式等，文字抓 DeleteFile、ctypes 等）；新增禁止項時同時加一個正例，確認檢查不會空過。→ T-004
- 用 uv 建 3.11 venv 跑 `pip install .` 會在 repo 留下 `build/` 與 `src/datagc.egg-info`，跑完要刪；venv 放 scratchpad。→ T-004
