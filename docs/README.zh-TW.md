# Training System

供組織自行架設的訓練、課程編輯與評量系統。

**[試用示範](https://teddashh.github.io/Training-System/demo/)** · 使用模擬資料。當天的變更保留在這個分頁，按「重設」可重新開始。

[English](../README.md) · [Español](README.es.md)

## 先上 SCORM 2004 職場課，再參加課後考試

工單寫了 120 件，推車上只有 108 件。打開**消失的十二件**，拉動滑桿，核對批號和待驗紀錄，再決定下一班能出哪些貨。其他三門課讓你比對匯款通知、查核 AI 草稿的交期承諾，或從文件歷程找回遺漏的段落。

[消失的十二件](https://teddashh.github.io/Training-System/demo/?lang=zh-TW&course=handover) · [四點前的匯款指示](https://teddashh.github.io/Training-System/demo/?lang=zh-TW&course=payments) · [AI 把預計寫成保證？](https://teddashh.github.io/Training-System/demo/?lang=zh-TW&course=ai) · [四份檔案，哪份才算數？](https://teddashh.github.io/Training-System/demo/?lang=zh-TW&course=digital-tools)

![交班領班用試算工具核對推車數量與工單，決定哪些貨可以出。](screenshots/handover-zh-TW.png)

跟著三節課的現場示範操作，再看工作檢核表。想試試自己的判斷，可以選「情境演練」看回饋。演練不計分，可以略過，也可以中途儲存，稍後接著練。

按「確認完課」和「儲存並關閉」，回到同一張課程卡，選「查看應試須知」。考試會換成另一張工單 B62，除了待驗品，還有一批要重工。這次能放行幾件？每份考卷有 5 題，限時 10 分鐘，80 分及格，最多考 2 次。題序與選項都會隨機排列。

切換成管理員，在「全班播放紀錄」留下講師回饋。考試成績由平台另行記錄。按「SCORM 教材 ZIP」可下載目前語言的教材和演練，套件只回報完課狀態與學習紀錄。匯入自己的學習平台後，請另外指派考試。

自學課程可在「課程設定 → 課後測驗」勾選「完課後開放考試」，考試對象選「僅限連結課程的參與者」。新匯入的台灣與美國課程已預設勾選，既有設定維持原狀。其他課程、個別指派或邀請仍可另行授予應試資格。[查看設定與 API](OPERATIONS.md#regional-courses-and-exams)。

想把範例搬到自己的站台，請用管理員身分在同一張課程卡下載教學 ZIP 和「講師用範例試卷（含解答，JSON）」。把 ZIP 上傳成自學課程，在「課後測驗 → 匯入試卷草稿」選擇 JSON，核對名稱、題數，再按「匯入草稿」。檢查題目和完課限制後，分別發布課程及試卷。範例解答已公開，正式考核前請換題。

同一門課可以掛多份考卷。學員可逐份查看開考時間、重考倒數和結果。展示站每頁顯示 20 筆活動紀錄，找到第 21 筆就停止搜尋。本機以一萬筆資料量測，第一頁處理時間中位數從 3.051 降至 0.489 毫秒。[端到端稽核與重跑步驟](E2E-AUDIT.zh-TW.md)

交班課請核對推車件數與待驗標籤。其餘三門課可比對來源文件，把判斷依據填進工作單。檢核表能下載成離線 HTML。離開時會保留尚未完成的操作。演練答錯能回到對應範例，展示考試評分後也會依錯題列出複習單元。相同單元只列一次，複習進度和完課紀錄分開保存。

請展開「講師資源」下載公開的附解答範例，正式考試請另行命題。自架站的必考未通過時，可從成績頁回原課複習。若講師換版或另一台裝置開啟相同的單一 SCO 教材，請依提示重新開課。原已取得的完課紀錄會保留。

## 匯入原創課庫草稿

60 門課共有 163 個選修練習，20 份考卷另有 100 道職場情境題及解析。請在隔離的新站設定套件目錄、站台網址、管理員工作階段檔案（權限 600）、全新匯入紀錄路徑和管理員編號。啟用後端環境後，從專案根目錄執行下列指令。

```bash
python3 scripts/build_original_library.py --output "$PACKAGES"
python3 scripts/import_original_library.py --url "$TRAINING_URL" --auth "$AUTH_FILE" \
  --packages "$PACKAGES" --record "$RECEIPT" --expected-admin "$ADMIN_ID" --link-finals
```

加上 `--link-finals` 時，17 份試卷會在相符課程完課後開放。另 3 份開發人員試卷涵蓋多門課，保留獨立草稿。省略旗標則全部獨立。續跑請沿用原始套件、紀錄和旗標。課程及試卷須分別審核發布，不會自動選課或寄信。

管理員選擇台灣或美國時才下載該區課庫。以相同功能版本在本機 Chromium 暖機後交錯量測，每版各開 7 個全新工作階段。四張課程卡的文字一致，首次顯示所需 JavaScript 解碼大小中位數從 593,003 降至 **509,436 位元組**，減少 14.1%。

## 要求學員通過考試才算完訓

新增台灣或美國的自學課程、匯入講師試卷時，勾選「須通過考試才能完訓」。要沿用現有草稿，在「課後測驗」選「設為必考」。這份試卷只能連到本課程，對象限本課學員，且不能有邀請或作答紀錄。審核教材與試卷後分別發布。

學員修完課才能應試，個別指派或訪客連結都不能跳過修課。第一次未通過時，訓練指派仍待完成。通過所有已發布的必考試卷後，成績報表才顯示「已完訓合格」。學習歷程保留修課完成日，指派紀錄另列最後一項考核合格的時間。既有課程沿用原設定。

本機 SQLite 實測 120 份試卷，其中 24 份必考。應試資格查詢的耗時中位數由 21.09 降至 15.23 毫秒，153 組交錯測量的結果完全一致。[操作與 API](OPERATIONS.md#mandatory-training)

## 可以做什麼

- 學習：修習課程、繼續 SCORM 教材，並追蹤必修訓練。
- 編輯：用 Studio 製作教材、匯入文件文字或上傳 SCORM 套件。
- 辦理梯次：安排訓練、辦理報名並記錄出席。
- 評量：建立考試、重複使用題庫並批改文字作答。
- 報表：查看完成情形、考試成績與試題分析，並匯出紀錄。
- 管理：管理人員、角色、組織設定、登入與電子郵件。

## 從一門台灣職場課程開始

[開啟示範版設定](https://teddashh.github.io/Training-System/demo/?route=%2FTraining-System%2Fdemo%2Fsettings)，按「瀏覽課程」。自行架設時，請以超級管理員登入，依序開啟「設定 → 設定 → 瀏覽課程」。

| 國家 | 教材 | 練習情境 |
| --- | --- | --- |
| 台灣 | 12 門繁體中文課程 | 跨班交接工單、隔離異常批次、協助顧客使用雲端發票載具 |
| 美國 | 12 門英文課程 | 查核供應商要求變更的 ACH 匯款資料、追蹤出貨批號、補登漏刷的工時 |

例如，選擇「製造現場的跨班交接與工單追蹤」，展開預覽 3 節教材、5 道情境題及答案解析。勾選一門或多門後按「新增草稿」，系統會為每門課建立一份已連結的考試。依公司程序調整內容後，再分別發布課程與考試。重複匯入會保留已編輯的內容。

兩地合計 **72 節教材、120 道試題**。切換國家不會更動介面語言。可查看[手機操作畫面](screenshots/curriculum-zh-TW.png)、[管理 API 與升級說明](OPERATIONS.md#regional-courses-and-exams)及[上游更新](../UPSTREAMS.md)。

Studio 支援含卡片在內的 33 種內容區塊。在本機 SQLite 測試中，讀取 400 筆版本紀錄的耗時中位數由 46.0 毫秒降至 **16.2 毫秒**，輸出一致。[量測方式](../UPSTREAMS.md#version-history-measurement)

## 從報名到看成績

先設定先修課程、報名期間與授課人員。課程可以搭配原生章節和 SCORM 教材。在「考試」從題庫分組抽題，預覽試卷，開考後查看已儲存的答案。閱卷後可複核成績或個別加開一次作答機會。可選用 Safe Exam Browser 設定檔。[程式題](DEPLOYMENT.md#optional-program-grading)另需隔離的評分服務。

本機重複匯入 12 門課的查詢次數由 **12 次減至 1 次**。501 人同時開始考試時，耗時中位數由 29.530 秒降至 16.719 秒。[測試條件與報表效能](../UPSTREAMS.md#training-workloads)

## 快速開始

安裝 Docker Engine 與 Compose v2。在儲存庫根目錄執行：

```bash
cp .env.example .env
chmod 600 .env
```

編輯 `.env`：將 `SECRET_KEY` 與 `POSTGRES_PASSWORD` 換成各自獨立的隨機值。本機試用保留 `DEBUG=true`，並設為 `DEMO_MODE=false`。服務提供者的憑證先留白。

```bash
docker compose up --build -d --wait
docker compose exec api python manage.py createsuperuser --username training-admin
docker compose exec api python manage.py shell -c "from training.models import User; u=User.objects.get(username='training-admin'); u.role='admin'; u.save(update_fields=['role'])"
```

依提示輸入管理員的電子郵件與密碼。最後一個指令會授予該帳號平台的「超級管理員」（Super administrator）角色。

開啟 <http://localhost:8080> 並登入。在側邊欄開啟「設定」，再點「設定」分頁（Settings → Settings），設定組織名稱與標誌、介面語言、登入方式及電子郵件。儲存後，若已啟用電子郵件，請按「寄送測試郵件給我」（Send test email to me）。

這是本機試用環境。請依[入門指南](GETTING-STARTED.md)完成第一個訓練流程，並參閱[部署指南](DEPLOYMENT.md)設定 HTTPS 與正式環境。

## 配合組織需求設定

在設定中輸入組織名稱並上傳標誌。介面可開放英文、繁體中文或西班牙文。編寫的教材保留原本語言。

登入可選 Microsoft Entra ID、Google Workspace，或使用密碼及電子郵件驗證碼的本機帳號。驗證碼需要可用的郵件服務。電子郵件可選 SMTP 伺服器、Microsoft 365 信箱或關閉。

由伺服器設定的欄位會顯示「由伺服器設定」（Set by the server）。可透過 `BRAND` 品牌套件在建置時變更色彩，請參閱[品牌指南](../DESIGN.md#brand-packs)。

![組織設定](screenshots/settings.png)
![登入設定](screenshots/settings-sign-in.png)

## 畫面

[課程](screenshots/courses.png) · [Studio](screenshots/studio.png) · [梯次](screenshots/sessions.png) · [考試](screenshots/exam.png) · [分析](screenshots/insights.png) · [手機版](screenshots/mobile.png)

## 文件

| 指南 | 用途 |
| --- | --- |
| [入門](GETTING-STARTED.md) | 完成第一個訓練流程 |
| [部署](DEPLOYMENT.md) | 安裝、設定、備份與升級 |
| [操作](OPERATIONS.md) | 管理人員、課程、梯次、考試與報表 |
| [入門課程庫](course-library-sources.md) | 建置並匯入 60 門課程草稿 |
| [整合](INTEGRATIONS.md) / [API](SIMPLE-TRAINING-API.md) | 查看原始碼整合方式與 API 契約 |
| [安全](../SECURITY.md) / [設計](../DESIGN.md) | 查看信任邊界與品牌套件 |
| [上游稽核](UPSTREAM-AUDIT.md) | 查看已實作功能與待補項目 |

## 開發

使用 Python 3.13 與 Node.js 24：

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python scripts/pillow_backport.py
npm ci --prefix frontend
npm ci --prefix vendor/scormly
DEBUG=true .venv/bin/python backend/manage.py check
python3 scripts/check_upstream_audit.py
```

Linux 開發環境需要 C 編譯器與 Python 3.13 標頭檔，才能套用並驗證 Pillow 修補程式。Docker 建置已包含這個步驟。

[本機開發指南](DEPLOYMENT.md#develop-locally)說明資料庫遷移與服務啟動。檢查包括 Django 測試、兩個前端建置、前端單元測試與 Studio 測試。並行檢查需要 PostgreSQL；瀏覽器流程需要獨立且已啟動的測試環境。

## 現況與限制

這是單一組織的工作區。尚未涵蓋所有上游功能，待完成項目記錄在稽核文件中。請在自己的部署環境驗證登入、寄信、還原與預期負載。

SCORM 1.2 與 2004 套件可包含多個學習單元。2004 定序支援先修條件、章節檢核、次數上限、自由選課、回上一節與重試。發佈前請核對[匯入限制](INTEGRATIONS.md#scorm-navigation)。本版未取得完整 SCORM 認證，未提供 cmi5 匯入、xAPI LRS、攝影機監考、上傳檔案作答或 OCR。

## 授權

新程式碼採用 [BSD 3-Clause](../LICENSE)。保留的上游原始碼維持原授權，詳見[第三方聲明](../THIRD_PARTY_NOTICES.md)。

[FOSSEE Yaksh](https://github.com/FOSSEE/online_test)提供保留的評量原始碼與遷移基礎。

[Scormly](https://github.com/dmmat/Scormly)提供整合的課程編輯器與匯出播放器。
