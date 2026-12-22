# Training System

供組織自行架設的訓練、課程編輯與評量系統。

**[試用示範](https://teddashh.github.io/Training-System/demo/)** · 使用模擬資料。當天的變更保留在這個分頁，按「重設」可重新開始。

[English](../README.md) · [Español](README.es.md)

![訓練首頁](screenshots/dashboard-zh-TW.png)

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
npm ci --prefix frontend
npm ci --prefix vendor/scormly
DEBUG=true .venv/bin/python backend/manage.py check
python3 scripts/check_upstream_audit.py
```

[本機開發指南](DEPLOYMENT.md#develop-locally)說明資料庫遷移與服務啟動。檢查包括 Django 測試、兩個前端建置、前端單元測試與 Studio 測試。並行檢查需要 PostgreSQL；瀏覽器流程需要獨立且已啟動的測試環境。

## 現況與限制

這是單一組織的工作區。尚未涵蓋所有上游功能，待完成項目記錄在稽核文件中。請在自己的部署環境驗證登入、寄信、還原與預期負載。

SCORM 支援單一 SCO 的 1.2/2004 執行功能子集，不支援多 SCO 定序，也未取得完整認證。LMS 不匯入 cmi5，也不提供 xAPI LRS。考試不支援監考、檔案上傳作答或隔離的程式執行環境。文件匯入只擷取文字，不包含 OCR 或投影片版面。

## 授權

新程式碼採用 [BSD 3-Clause](../LICENSE)。保留的上游原始碼維持原授權，詳見[第三方聲明](../THIRD_PARTY_NOTICES.md)。

[FOSSEE Yaksh](https://github.com/FOSSEE/online_test)提供保留的評量原始碼與遷移基礎。

[Scormly](https://github.com/dmmat/Scormly)提供整合的課程編輯器與匯出播放器。
