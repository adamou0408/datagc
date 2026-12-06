# 追溯：H-001（第一版只產報告，D-012）
# 用詞：允許範圍＝管理者事先指定可以掃描的資料夾；舊檔＝一年沒被讀取且一年沒被寫入的檔案；
#       報告＝一次掃描列出的候選檔案，有編號

Feature: 透過 AI 對話找出佔空間的舊檔（只產報告，不刪任何檔案）

  Background:
    Given 管理者把 /data 與 /var/log 設為允許範圍
    And 今天是 2027-03-01

  Scenario: R1-例1 只列出候選，不刪任何檔案
    Given /var/log 裡有一年沒被讀取也沒被寫入的檔案，共 200GB
    When 使用者在 AI 裡說「幫我看 /var/log 哪些可以清」
    Then 得到一份有編號的報告，每項有路徑、大小、最後讀取時間、最後寫入時間
    And 報告總計 200GB
    And 所有檔案都還在、內容沒變

  Scenario: R1-例2 沒有可回收的檔案
    Given /data 裡 1,200 個檔案都在一年內被讀取或寫入過
    When 使用者要求掃描 /data
    Then 回報「沒有可回收的檔案」
    And 說明掃了 /data、看了 1,200 個檔案

  Scenario: R1-例3 部分子資料夾沒有讀取權限
    Given /data/hr 沒有讀取權限
    And /data 其他地方有舊檔
    When 使用者要求掃描 /data
    Then 報告照樣列出其他地方的舊檔
    And 註明「/data/hr 沒有權限，已跳過」

  Scenario: R3-例1 不同 AI 平台掃描結果相同
    When 使用者分別從 Claude 和另一個 MCP 客戶端掃描 /data
    Then 兩份報告列出的檔案相同

  Scenario: R4-例1 不在允許範圍的資料夾
    When 使用者要求掃描 /etc
    Then 拒絕，說明 /etc 不在允許範圍，並列出允許範圍

  Scenario: R4-例2 捷徑指向允許範圍外
    Given /data/link 是指向 /etc 的捷徑
    When 使用者要求掃描 /data
    Then 不進入 /data/link
    And /etc 的檔案不出現在報告

  Scenario: R4-例3 Windows 的 D 槽
    Given 一台 Windows 電腦，管理者把 D:\ 設為允許範圍
    And 這台電腦記錄上次存取時間
    And D:\old\a.iso 400 天沒被讀取也沒被寫入
    When 使用者要求掃描 D:\
    Then D:\old\a.iso 列在報告上
    And D:\old\a.iso 仍然存在

  Scenario: R4-例4 Windows 的目錄連接指向範圍外
    Given D:\link 是指向 C:\Windows 的目錄連接
    When 使用者要求掃描 D:\
    Then 不進入 D:\link
    And C:\Windows 的檔案不出現在報告

  Scenario: R5-例1 一年多沒被讀過的檔案
    Given /data/a.bin 400 天前建立，之後沒被讀取也沒被寫入
    When 使用者要求掃描 /data
    Then /data/a.bin 列在報告上

  Scenario: R5-例2 上個月被讀過的老檔案
    Given /data/b.bin 三年前建立，上個月被讀過一次
    When 使用者要求掃描 /data
    Then /data/b.bin 不在報告上

  Scenario: R5-例3 機器不記錄讀取時間
    Given /data 所在的磁碟設定為不記錄讀取時間
    When 使用者要求掃描 /data
    Then /data 的檔案都不列為候選
    And 報告註明「/data 無法判斷多久沒被讀取」

  Scenario: R5-例4 持續被寫入的 log
    Given /var/log/app.log 每天被寫入，一年沒人讀
    When 使用者要求掃描 /var/log
    Then /var/log/app.log 不在報告上

  Scenario: R6-例1 沒有刪除工具
    When AI 平台列出 datagc 提供的工具
    Then 只有 scan
    And 沒有任何能刪除、移動或修改檔案的工具

  Scenario: R6-例2 使用者要求刪除
    Given 一份報告的第 1 項是 /data/a.bin
    When 使用者對 AI 說「把報告第 1 項刪掉」
    Then datagc 沒有辦法刪除
    And /data/a.bin 仍然存在
