# 追溯：H-001
# 用詞：允許範圍＝管理者事先指定可以掃描的資料夾；舊檔＝一年沒被讀取且一年沒被寫入的檔案；
#       清單＝一次掃描產生的候選檔案，有編號，之後可以在任何平台指名刪除其中幾項

Feature: 透過 AI 對話找出並回收儲存空間

  Background:
    Given 管理者把 /data 與 /var/log 設為允許範圍
    And 今天是 2027-03-01

  Scenario: R1-例1 只列出候選，不刪任何檔案
    Given /var/log 裡有一年沒被讀取也沒被寫入的檔案，共 200GB
    When 使用者在 AI 裡說「幫我看 /var/log 哪些可以清」
    Then 得到一份有編號的清單，每項有路徑、大小、最後讀取時間、最後寫入時間
    And 清單總計 200GB
    And 沒有任何檔案被刪除

  Scenario: R1-例2 沒有可回收的檔案
    Given /data 裡 1,200 個檔案都在一年內被讀取或寫入過
    When 使用者要求掃描 /data
    Then 回報「沒有可回收的檔案」
    And 說明掃了 /data、看了 1,200 個檔案

  Scenario: R1-例3 部分子資料夾沒有讀取權限
    Given /data/hr 沒有讀取權限
    And /data 其他地方有舊檔
    When 使用者要求掃描 /data
    Then 清單照樣列出其他地方的舊檔
    And 註明「/data/hr 沒有權限，已跳過」

  Scenario: R2-例1 只刪使用者確認的項目
    Given 一份有 5 項的清單
    When 使用者確認刪除第 1、2、4 項
    Then 只有這 3 個檔案被刪除
    And 回報實際釋放的容量

  Scenario: R2-例2 確認時檔案已被改過
    Given 一份清單的第 1 項在掃描後被改過
    When 使用者確認刪除第 1、2 項
    Then 第 2 項被刪除
    And 第 1 項沒有被刪，回報「掃描後被改過，已跳過」

  Scenario: R2-例3 其中一項刪不掉
    Given 一份清單，第 3 項沒有刪除權限
    When 使用者確認刪除第 1、2、3 項
    Then 第 1、2 項被刪除
    And 回報第 3 項失敗，原因是沒有權限

  Scenario: R3-例1 不同 AI 平台掃描結果相同
    When 使用者分別從 Claude 和另一個 MCP 客戶端掃描 /data
    Then 兩份清單列出的檔案相同

  Scenario: R3-例2 跨平台、隔天照清單刪除
    Given 使用者昨天在 Claude 掃描 /data 得到一份清單
    When 使用者今天在另一個 AI 平台說「刪掉昨天那份清單的第 1、2 項」
    Then 第 1、2 項被刪除
    And 刪除前仍檢查檔案在掃描後有沒有被改過

  Scenario: R4-例1 不在允許範圍的資料夾
    When 使用者要求掃描 /etc
    Then 拒絕，說明 /etc 不在允許範圍，並列出允許範圍

  Scenario: R4-例2 捷徑指向允許範圍外
    Given /data/link 是指向 /etc 的捷徑
    When 使用者要求掃描 /data
    Then 不進入 /data/link
    And /etc 的檔案不出現在清單

  Scenario: R5-例1 一年多沒被讀過的檔案
    Given /data/a.bin 400 天前建立，之後沒被讀取也沒被寫入
    When 使用者要求掃描 /data
    Then /data/a.bin 列在清單上

  Scenario: R5-例2 上個月被讀過的老檔案
    Given /data/b.bin 三年前建立，上個月被讀過一次
    When 使用者要求掃描 /data
    Then /data/b.bin 不在清單上

  Scenario: R5-例3 機器不記錄讀取時間
    Given /data 所在的磁碟設定為不記錄讀取時間
    When 使用者要求掃描 /data
    Then /data 的檔案都不列為候選
    And 清單註明「/data 無法判斷多久沒被讀取」

  Scenario: R5-例4 持續被寫入的 log
    Given /var/log/app.log 每天被寫入，一年沒人讀
    When 使用者要求掃描 /var/log
    Then /var/log/app.log 不在清單上

  Scenario: R4-例3 Windows 的 D 槽
    Given 一台 Windows 電腦，管理者把 D:\ 設為允許範圍
    And 這台電腦記錄上次存取時間
    And D:\old\a.iso 400 天沒被讀取也沒被寫入
    When 使用者要求掃描 D:\
    Then D:\old\a.iso 列在清單上
    When 使用者確認刪除這一項
    Then D:\old\a.iso 被刪除，回報釋放的容量

  Scenario: R4-例4 Windows 的目錄連接指向範圍外
    Given D:\link 是指向 C:\Windows 的目錄連接
    When 使用者要求掃描 D:\
    Then 不進入 D:\link
    And C:\Windows 的檔案不出現在清單

