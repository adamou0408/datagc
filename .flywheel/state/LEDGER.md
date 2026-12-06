# LEDGER：資源帳本

> 每個任務結束時由 lead 新增一列（`handoff` 或 `verify` 之後）。只增不改。
> 目的：看得出算力花在哪、哪裡在重工、每次花費留下了什麼可以重複使用的資產。
> 模式：full（多角色）／single（單一 session）／low。中斷次數：因為逾時、服務不穩、額度用完而被迫換模型或重來的次數。
> 規模：S（一次對話內完成）／M（需要交接一次）／L（多次交接）。有實際 token 數就寫在備註。

| 日期 | 任務 | 角色 | 模式 | 模型層級 | 地端或雲端 | 規模 | 退回次數 | 問使用者次數 | 中斷次數 | 留下的資產 | 備註 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-06 | 安裝 flywheel＋H-001 L1 | lead | single | strong | 雲端 | S | 0 | 2 | 0 | H-001 假設卡、OQ-001～003、D-001 | 空 repo，安裝無衝突 |
| 2026-12-06 | 上手練習 4～6＋H-001 R5 | lead | single | strong | 雲端 | S | 0 | 2 | 0 | H-001 R5 與 3 個例子、KNOWHOW 舊檔定義 | 補充 0／1 次；開場先接錯成 flywheel 專案（多 repo session） |
| 2026-12-06 | H-001 L2→L3（例子、情境、規格）＋H-002 L1＋封存舊對話 | lead | single | strong | 雲端 | S | 0 | 9 | 0 | 14 個驗收情境、specs/H-001-reclaim.md、H-002 假設卡 | 例子對齊三輪各 3 題；OQ-005 待答 |
| 2026-12-06 | T-001 H-001 實作（scan／reclaim MCP server） | implementer＋verifier | full | standard | 雲端 | M | 1 | 1 | 0 | Python MCP server、60 個測試（14 個情境）、捷徑與競態防護 | 退回 1 次：掃描經中間捷徑外洩範圍外檔名 |
| 2026-12-06 | T-002 H-001 支援 Windows（變更分流＋實作） | lead＋implementer＋verifier | full | standard | 雲端 | M | 1 | 2 | 0 | Windows 儲存來源、paths 規則、89 個新測試、8 個真機測試 | 退回 1 次：Python 3.11／3.12 isabs 差異；真機部分待使用者 Windows 驗證 |
| 2026-12-06 | T-003 Windows 測試修正＋T-004 拿掉刪除（未驗收，專案暫停） | lead＋implementer | full | standard | 雲端 | M | 0 | 5 | 1 | 只讀靜態檢查測試、R6、14 個情境、Windows 真機掃描測試 | 中斷 1：使用者暫停專案，驗收未完成；使用者對刪檔工具感到恐懼 → D-012 |
