# OpenCode Case Investigator

使用者選擇程式、填寫執行位置與異常現象後，便可在案件中與查案助理對話，並附上或貼上 PNG、JPEG 圖片。所有已登入的內部帳號都能瀏覽案件列表與對話。點選左側「案件對話」右邊的三橫線篩選圖示，可依「已解決」、「部分有幫助」、「未解決」或「尚未回饋」篩選，並搭配程式名稱或對話標題搜尋。按 × 或再次選取同一分類可清除篩選。開啟案件後可直接複製網址（例如 `/tools/cases/?case=ses_abc123`）分享，收件者登入後會回到該案。案件對話標題區會顯示回饋結果，所有已登入的內部帳號皆可查看。只有案件建立者能在助理回覆後填寫、修改或取消回饋，管理員接手對話後也不會取得回饋權限。只有建立者或管理員可追問、重試或終止查案，也可從左側案件列右端的「⋯」重新命名或刪除對話。主標題與副標題可分別設定，留空時沿用程式名稱與 OpenCode session 名稱。刪除範圍為查案服務中的案件及訊息，run root、案件工作檔及上游 OpenCode session 保留。通過內部身分判定的 Gitea 管理員可接續案件及維護程式索引。

每次登入後，工作區會列出自己建立、已有助理回覆且尚未評分的案件，調查中的案件暫不列入。可點擊案件另開分頁查看對話，或直接評分。按鈴鐺斜線圖示會停止該案日後的登入提醒，仍可在案件內評分。最近一次操作可於 5 秒內復原。「稍後再說」只關閉這次的提醒。

## 專案結構

| 位置 | 維護內容 |
| --- | --- |
| `frontend/src/App.jsx` | 工作區導覽、目前案件與送出狀態。`main.jsx` 將應用程式掛載到頁面。 |
| `frontend/src/auth/`、`investigations/`、`admin/` | 登入與 session 更新、報案表單與案件對話、管理員設定。共用元件放在 `shared/`。 |
| `backend/run_api.py`、`backend/app.py` | 啟動 Waitress、註冊 Traefik 路由，以及組裝 Flask 應用程式。 |
| `backend/investigator/routes/` | OAuth、程式索引、管理設定、案件與回合的 HTTP 入口。 |
| `backend/investigator/` | 應用設定、站台連線、HTTP 日誌與 SQLite 初始化及升級。 |
| `backend/investigator/investigations/` | 案件存取與調查流程。`runner.py` 執行 OpenCode 回合，`history.py` 同步歷程與用量。 |
| `backend/investigator/workspace/` | 本機與 SSH 站台的案件工作目錄、Git 與唯讀查詢工具。Makefile 將遠端執行需要的腳本一併打包。 |

Vite 將前端及素材建置到 `frontend/dist/`。原始碼服務與單檔執行檔使用同一份產物，支援多層 Traefik 子路徑。

## 建置與執行

開發版本為 Python 3.9。Makefile 預設使用 PATH 中的 `python3.9`，接受 Python 3.9.10 以上版本（含 3.9.10）。也可以用 `make PYTHON=/path/to/python3 test` 指定 Python 3.9.10 以上的直譯器。現有的 `backend/venv` 也只檢查最低版本，不要求與指定直譯器的主、次版本相同。打包使用 PyInstaller 6.22.3，支援 Python 3.9.10 靜態連結且另外提供 shared library 的安裝方式。打包主機需有與直譯器版本相符的 shared library（Python 3.9 為 `libpython3.9.so.1.0`），並提供 SQLite、SSL 和 ctypes。若主機只有靜態庫 `libpython3.9.a`，可直接使用下方 GitHub Actions 建好的 RHEL 8 執行檔。執行服務的帳號需要 Git、repository 唯讀權限與執行目錄讀寫及進入權限。

建置主機需提供 Node.js（20.19 以上的 20.x，或 22.12 以上）及 npm。`make frontend` 依 lockfile 安裝套件並執行 Vite。`make run`、`make test`、`make executable` 都會先建置前端。單檔執行檔已內含建置產物，可在未安裝 Node.js 的主機執行。開發約定見 [AGENTS.md](AGENTS.md)。

```sh
make backend
make test
make executable
```

`make venv` 與依賴安裝會重用有效的 `backend/venv`，不會重新建立或切換其 Python。若出現環境不完整、缺少 pip 或版本不符的訊息，請先退出已啟用的虛擬環境，將舊目錄移到備份位置，再用 `make venv PYTHON=/absolute/path/to/python3.9` 建立環境，接著執行 `make`。請確認該直譯器包含 `ensurepip`／venv 支援；Debian／Ubuntu 可安裝與該直譯器版本相符的 venv 套件。使用絕對路徑可避免 PATH 中舊 venv 的同名指令指向錯誤版本。

### 從 GitHub Releases 下載 RHEL 8 x86_64 執行檔

在 GitHub 的 **Releases → Draft a new release** 選擇或建立 tag，按 **Publish release**。流程會從該 tag 建置前端，在 AlmaLinux 8.10 使用 Python 3.9.10 執行後端測試與打包，再以一般使用者在 Red Hat UBI 8.10 啟動驗證。成功後，該版本的 **Assets** 會列出：

- `case-investigator-rhel8-x86_64` 為 RHEL 8 x86_64 單檔執行檔。直接下載後，執行 `chmod +x case-investigator-rhel8-x86_64` 即可加上執行權限。
- `case-investigator-rhel8-x86_64.tar.gz` 包含有執行權限的 `case-investigator` 與 `config.example.yml`。
- `case-investigator-rhel8-x86_64.tar.gz.sha256` 用於驗證壓縮檔。

推送到 `main`、推送 `v` 開頭的 tag 或手動執行 **Actions → Build RHEL 8 binary → Run workflow**，也能從該次執行的 **Artifacts** 下載壓縮檔及校驗檔。從 Release 下載這兩個檔案，或解開 Actions artifact 的 ZIP 後，可在 RHEL 8 x86_64 主機執行以下指令。執行檔已包含 Python 與前端。服務帳號的環境需提供 Git，以供開案時更新 repository。

```sh
sha256sum -c case-investigator-rhel8-x86_64.tar.gz.sha256
tar xzf case-investigator-rhel8-x86_64.tar.gz
```

首次部署請依下節建立 `config.yml`。若 Gitea 或 OpenCode 使用公司 HTTPS 憑證，請確認公司 CA 已加入 RHEL 的信任清單，並在啟動服務的環境設定 `SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt`。已有設定檔的部署可直接執行下列指令。

```sh
./case-investigator --config /path/to/config.yml
```

## 部署設定

在專案根目錄執行以下指令。將範例的主機、目錄、網域和 Gitea OAuth 憑證替換成部署環境的值。`config.yml` 已由 Git 忽略。

```sh
cp config.example.yml config.yml
chmod 600 config.yml
vi config.yml
make run
```

預設從啟動時的工作目錄讀取 `config.yml`。其他位置可用 `make run CONFIG=/path/to/config.yml`，或 `backend/dist/case-investigator --config /path/to/config.yml`。修改設定後重新啟動服務。指定檔案時，所有服務設定都取自該檔。既有部署在未指定檔案且工作目錄沒有 `config.yml` 時，仍可使用舊版環境變數。

- **服務監聽埠** `server.port` 必填，請指定 1 到 65535 的整數。使用舊版環境變數啟動時須設定 `PORT`。若指定埠已被占用，服務會停止啟動。經 Traefik 登入時，Gitea 回呼網址由公開入口與子路徑決定。
- **程式執行位置**須可讀取、可進入。測試與附件使用執行站點設定的共享工作區。開啟可追問的案件時，系統會在原站點檢查執行目錄。若目錄遺失、權限不足或站點無法連線，追問區會顯示原因並暫停追問與重試，既有對話仍可閱讀。恢復後可按「重新檢查」。送出時後端會在儲存追問、同步 Git 和呼叫 OpenCode 前再次確認目錄。
- **內部身分**依部署設定的 `access_policy.account_email_domains` 與 `excluded_account_prefixes` 判定。完整比對 Gitea email 網域，先排除 email 帳號部分以指定字串開頭者，兩者都忽略大小寫。例如網域設為 `example.invalid`、前綴設為 `demo_` 時，`alice@example.invalid` 可登入，`DEMO_alice@example.invalid` 和 `alice@sub.example.invalid` 都會被拒絕。前綴針對 email 的 @ 左側。只有通過內部身分判定後才繼承 Gitea admin。
- **Session 簽章**保護瀏覽器中本服務的登入 cookie。登入有效期為 12 小時，一般操作會續期，背景檢查登入狀態與讀取模型快取不會延長登入時間。首次啟動會在 `server.state_dir` 下的 `cases.sqlite` 自動建立隨機金鑰，後續重啟沿用。此目錄及備份限服務帳號存取。既有部署若要繼續使用原金鑰，可將舊 `SESSION_SECRET` 放入選用欄位 `server.session_secret`。更新前簽發的 cookie 沒有 email 欄位，需重新登入一次；日後更新內部帳號規則並重啟，既有 session 在下次 API 請求也會套用新規則。
- **Gitea repository 搜尋**使用部署設定的 `gitea.token` 個人存取權杖，列出該 token 可讀取的公開與私有 repository。未設定時，使用目前登入管理員的 Gitea OAuth token；更新後既有管理員需重新登入以授權 `read:repository`。Git 抓取及更新原始碼仍使用 `gitea.token` 或服務帳號既有的 Git 認證。
- **Gitea 登入回呼**為 `server.public_origin` 加 `server.prefix` 加 `/auth/callback`。將完整回呼登錄到 Gitea OAuth 應用程式，並填入 `gitea.client_id`、`gitea.client_secret`。
- **上游服務**在 `opencode.url` 填專用 OpenCode Server 的基底位址。可用 `opencode.model` 指定共用預設模型，格式為 `providerID/modelID`，只以第一個斜線分隔。若啟用 Basic Auth，設定 `opencode.password` 與選用的 `opencode.username`。後端與 OpenCode 需能以相同絕對路徑存取 run root，OpenCode 也須能讀取案件子目錄（例如以相同服務帳號執行）。

## 共用查案模型與預估反應時間

管理員在「設定 → Model & Agent → 共用模型設定」維護一份所有執行主機共用的模型清單，至少保留一個選項並指定預設模型。每個模型可手動填寫「功能強度」（最多 200 字）。儲存後立即套用，設定保存在 SQLite。建案可先選模型或先選主機，切換主機會保留選擇。建案與重新調查時，後端會檢查所選模型是否仍在共用清單內。

可加入的模型與儲存時的驗證都來自網站主機 `opencode.url` 的 `/config/providers`。請在各站的 OpenCode 部署相同的 provider 和模型 ID，並指向同一個模型服務。共用設定不會修改各站 OpenCode 的連線設定。

- 新案會記住選定的完整模型 ID，首次調查、追問、重試及管理員接手都會沿用。若移除選項，仍需在 OpenCode 保留該模型才能繼續這些案件。
- 首次升級時，優先沿用已設定的完整模型清單。若多台主機都有清單，優先使用網站主機，其次依 `ssh_sites` 順序選用第一份。只有單一預設值時也依此順序選擇。設定有差異時會記錄採用的主機，保留原 `site_models` 資料表供查核，避免合併時重新開放已停用的模型。
- 若舊版只有全站預設模型，會沿用該值。沒有資料庫設定時讀取 `opencode.model`，未指定時交由 OpenCode 選擇。未記錄模型的舊案件每回合讀取共用預設值。
- 若要啟用預估時間，在私有 `config.yml` 的 `opencode` 下增加 `model_probes`，每個 provider 對應一個支援串流的 Chat Completions 網址。修改 YAML 後重新啟動服務。以下範例的 `gateway/vendor/fast` 會以 `vendor/fast` 送出。

```yaml
opencode:
  # 保留原本的 url、workspace_root 等設定
  model_probes:
    gateway:
      url: "https://gateway.example.invalid/v1/chat/completions"
      headers:
        X-User: "{env:USER}"
```

`headers` 可省略。引用的環境變數須在網站服務啟動前設定，缺少時會顯示設定錯誤。網站後端只對已設定探測網址且開放的模型送出短測試訊息，使用串流模式與 `max_tokens: 256`，不傳送案件內容。探測會耗用模型額度。實際案件仍由 OpenCode 執行。

服務啟動或新模型加入時立即探測，之後每 180 秒更新。相同完整 ID 在多台主機間共用結果，同一模型不重複執行，最多同時探測 8 個模型。即使沒有瀏覽器開啟，後端也會更新。建案頁每 30 秒讀取一次快取，不會觸發探測。快取只保留在服務記憶體中。

「預估反應時間」取近 12 分鐘內最近 3 次有效樣本的中位數，不足 3 次時使用現有樣本。計時從送出測試開始，到第一段非空白的 `delta.content` 為止，忽略心跳及思考內容。這是短訊息的等候估計，實際查案還會受輸入長度、工具執行與推理時間影響。

| 繁忙程度 | 所有模型共用的等待時間 |
| --- | --- |
| 1 順暢 | 少於 3 秒 |
| 2 正常 | 3 秒以上，未滿 10 秒 |
| 3 繁忙 | 10 秒以上，未滿 30 秒 |
| 4 非常繁忙 | 30 秒以上，未滿 60 秒 |
| 5 極度繁忙 | 60 秒以上，或最新一次探測逾時 |

連線上限 5 秒，整次探測上限 180 秒。逾時（含 HTTP 408、504）直接套用第 5 級，秒數顯示「暫無估計」，並在服務日誌寫入 `Model probe timeout` 與模型 ID。其他錯誤、未設定探測或超過 6 分鐘未更新會顯示「尚無資料」。上述情況都不會停用模型。

### 使用其他模型重新調查

案件建立者與管理員可以從案件右上角或側欄的「⋯」選擇「使用其他模型重新調查」。確認原案程式、主機、執行路徑、首次提問和附件後，從共用清單選擇另一個模型，按「建立新案件並調查」。沒有替代模型時，請管理員先在「Model & Agent」加入其他選項。舊案件若沒有記錄指定模型，會參考首次提問的用量紀錄，仍查不到時會提示使用者自行確認。

- 後端從原案讀取首次提問與圖片，重新檢查目錄和目前的程式索引，依一般建案流程準備獨立工作區與 OpenCode session。檔案和程式版本可能已經改變。
- 新案由發起重新調查的人建立。原案的後續追問、回覆、回饋及用量不會帶入。新案的追問與重試沿用新模型。
- 兩案在對話上方互相連結，可點選切換或在新分頁開啟。刪除任一案件只會解除關聯，另一案的資料會保留。

## 服務日誌

服務同步輸出到終端機 stderr 和 `server.state_dir/logs/case-investigator.log`。可用 `logging.directory` 指定目錄。日誌包含啟動及監聽位址、HTTP 狀態與耗時、案件建立、Git 同步、OpenCode 等待與回覆。

以主機當地午夜為切點，跨日後的第一筆紀錄會將舊檔更名為 `case-investigator.log.YYYY-MM-DD`。服務在啟動和輪替時清理超過 `logging.retention_days` 的日期檔，預設保留前 14 天及當天。可用 `tail -F` 持續查看目前的日誌。

## Traefik

將 `server.traefik-api.enable` 設為 `true`，並在同一區塊填入管理 API 的基底網址 `url` 與 Bearer `token`。服務啟動時會呼叫 `PUT /v1/routes/case-investigator`，將 `server.prefix` 轉送至服務的 HTTP 監聽位址與埠，並保留路徑前綴。啟用時，`server.bind_host` 須填入 Traefik 可連到的具體位址。註冊失敗會停止啟動，HTTP 409 表示路由衝突。省略此區塊或將 `enable` 設為 `false` 時，服務會略過註冊。

Gitea 管理員可從查案工作區的「設定」開啟 `<server.prefix>/setting`。入口預設導向程式索引。四個分類皆可直接加入書籤。

| 分類 | 網址（接在 `server.prefix` 後） |
| --- | --- |
| Program Catalog（程式索引） | `/setting/program-catalog` |
| Model & Agent | `/setting/model-agent` |
| Skills | `/setting/skills` |
| System Monitor | `/setting/monitor` |

## 查案資料與執行方式

1. 管理員在「Program Catalog」須填寫程式名稱與含檔名的絕對路徑（後端確認檔案存在後才儲存），可搜尋 Gitea repository。選取 repository 時須指定 main 或 master，並可填入口檔。未指定 repository 時，直接依 run root 的內容查案。Repository 搜尋使用已設定的 Gitea token，未設定時查詢公開清單。同步使用服務帳號預設的 Git credential helper。
2. 在案件站點的 `workspace_root` 建立工作區，建立前至少須有 1 GiB 可用空間。SSH 站點在遠端執行檢查與建立。每案使用獨立的 case-investigator- 加 32 位十六進位識別碼目錄。新建時以 rmdir 回收該位置同格式、服務帳號擁有且為空的舊目錄。工作區的保留期限由共享儲存的清理政策決定，請另行確認。續問時若目錄已清空、消失或不在目前設定的根目錄下，會重建工作區並從 SQLite 還原歷次圖片。原目錄的測試產物不會搬移。
   設定 repository 時，各提問以指定 main/master 分支準備 source/。cases.revision 保存建案版本，messages.source_revision 保存該提問提供給 Agent 的版本，自動 continue 共用。
3. 案件擷取執行位置第一層最多六個 log、err、out 檔，各取末尾 6000 bytes。程式入口最多擷取前 32000 bytes。OpenCode 可以從 run root 檢閱執行資料，也可以依案件提供的原始碼路徑讀取完整 checkout。
4. 每案有獨立 OpenCode session。首次查案、使用者追問和管理員接手時，後端都指定 `investigate-web` agent。部署時須讓 OpenCode 從使用者提供的 run root 也能載入這個 agent。管理員可在程式索引選填 OpenCode Skills。新案件會將索引中的程式路徑傳給 agent，並允許 `read`、`glob`、`grep` 存取程式所在目錄及子目錄。管理員儲存索引時，也會記錄 symlink 解析後的程式目錄。若舊索引的 symlink 指向另一個目錄，或部署目標更換目錄，請重新儲存索引並開新案。另依所選 Skill 授權其名稱與附檔目錄。Skill 名稱沿用開案時的設定，Shell 查案指令依下方規則授權。部署時使用專用且受限的 OpenCode 作業系統帳號，限制可讀取的部署資料範圍。升級前建立的 session 仍使用原快照目錄；要調查 run root 請重新開案。模型和 provider 憑證由 OpenCode 自己管理。報案與追問可連續貼圖或一次選取多張 PNG、JPEG，整次請求含文字及附件上限為 6 MiB。每則提問依縮圖順序從 1 重新編號，移除圖片後會自動重排。原圖依序寫入案件工作區的 `attachments/message-<訊息編號>-001.png`、`message-<訊息編號>-002.jpg` 等檔案。後端逐張傳送序號和路徑，請 agent 用 `read` 開啟，方便使用者在同次提問中指稱「第一張圖片」、「第二張圖片」。舊案件的單張附件沿用原檔名。聊天室預覽沿用 SQLite 中的附件。圖片辨識仍取決於工具與模型的影像能力。
5. 瀏覽器先儲存使用者訊息，再等待該回合回覆。服務使用本機檔案鎖避免同案並行送出。等待 OpenCode 調查回覆沒有應用程式時限。案件擁有者或管理員可以點「終止查案」中止該次回合，再於同案繼續提問。代理層的連線逾時需另行設定。案件及附件保存在部署環境。此版以單機部署為目標。

查案使用 OpenCode 的 read、grep、glob 查閱工作目錄以外的資料時會自動放行。讀取範圍依執行 OpenCode serve 的 Linux 帳號權限；檔案寫入工具維持拒絕，Bash 仍依案件規則審核。既有案件在下一個查案回合更新。

所有案件都能使用 RHEL 8.10 的檔案查詢指令。在每個 OpenCode v1 serve 帳號的設定目錄安裝來自 `ObsidianDrake/opencode_config` 的 `plugins/case-shell.js` 至 `plugins/case-shell.js`，並重新載入 serve。轉接檔利用 `tool.execute.before` 處理有回合標記的 investigate-web 查詢。模型可直接使用一般 tcsh 語法，網站以正規表示式解析指令、參數及管線，逐次核准，再由案件專用執行器使用固定工具和參數執行。未載入轉接檔的站點仍可使用回合前綴。直接比對兩份部署程式或 QC 輸出時使用 `diff -u old.pl new.pl` 或 `cmp -s old.pl new.pl`，結束碼 1 表示有差異。也支援 `cat`、`head`、`tail`、`grep`（`-F` 搜尋固定字串）、`wc` 與 `sha256sum`。支援多檔 grep、wc，及 diff -ru 遞迴比對兩個目錄。目錄比對合計上限 2048 個項目與 64 MiB，遇到無法安全讀取的項目會停止。相對路徑以本次 workdir 為準（預設為案件 session 目錄），跨目錄比對可使用本案快照及登錄程式目錄下的絕對路徑。

所有案件的 OpenCode session 都直接允許 `git`、`/usr/bin/git` 和 `/usr/bin/curl`，無須勾選 Skill 或登錄 repository。Git 子命令、Git 選項、curl 目的地與 HTTP 方法均由工具處理。agent 查案時須遵守唯讀指示，這三種命令本身具有服務帳號可用的讀寫及網路能力。複合指令中的其他命令各自適用對應的權限。部署新版 webservice 後，既有案件會在下一個回合更新 session 權限。

可用 `file -- program` 辨識檔案類型，`file -L -- program` 會核對連結目標位於案件可查閱的目錄。`find . -maxdepth 3 -type f -name '*.pl'` 支援依名稱、類型及深度搜尋，會略過隱藏項目，不跟隨符號連結、不跨檔案系統，搜尋限時 15 秒。若要查站點如何初始化程式環境，可對案件目錄外明確指定的非隱藏 `cshrc` 或 `cshrc.<名稱>` 一般檔案執行 `grep -En 'setenv PATH|source ' /path/to/cshrc.demo | head -n 50`。查詢發行版可直接執行 `lsb_release -a` 或 `/usr/bin/lsb_release -rs`。

檔案查詢外掛支援 `grep -En -A 3 'error|failed' job.log | tail -n 20` 等管線。需要額外查詢選項時，執行器將輸入檔案掛入唯讀環境；站點需提供 `/usr/bin/bwrap`、`/usr/bin/ldd`、`libseccomp.so.2`，並允許服務帳號建立 user namespace。更新各站點的 `plugins/case-shell.js` 並重啟 OpenCode serve，以支援新回合標記 `CASE_FILE_QUERY_TURN`。

檔案查詢只開啟授權目錄下的非隱藏一般檔案，符號連結的實體目標也須在授權範圍內。每個輸入上限 32 MiB，輸出超過 256 KiB 會標示截短。檔案交給固定系統工具處理，允許用 head、grep 或 sed -n 起訖行p 篩選輸出。站點工作程序與 OpenCode 使用同一個私有家目錄，執行主機需提供系統 Python 3 或 RHEL 8 的 platform-python。回合結束後服務清理查詢用的暫存目錄。

在「Program Catalog」勾選 `gitea-api` 並指定 repository，即授權 `investigate-web` 在該站點直接執行唯讀 Gitea 查詢。助手載入 Skill 後，直接用一次 `/usr/bin/curl` 執行 GET，讀取 JSON 與 HTTP 狀態。在各站啟動 `opencode serve` 前設定該程序的 `GITEA_TOKEN`；若由 LSF 啟動，須將變數帶到執行節點。啟動環境變更後需重啟 serve。webservice 傳給 agent 的指令只含變數名稱，tcsh 在站點展開認證 header，適用 curl 7.61.1。展開的值會出現在 curl 的程序參數中，同一 serve 的子程序也可能繼承該變數。

查設計依據時，先從目標行的變更 commit message 找到 PR，讀取 PR 本文後再查明確引用的 issue 和留言。缺少引用時回報證據缺口。

查指定或直接引用的 issue 時，可讀取同一 Gitea 站台任一個服務帳號有權存取的 repository 的 issue 本文與留言，不需在程式索引登錄需求單所在的 repo。此權限使用站點服務帳號的 token，可能取得登入者個人帳號無權讀取的 private issue；請依查案服務的使用範圍配置 token。PR 本文與 PR commit 清單限建案時的程式碼 repository。後續修改程式索引只影響新案。先前勾過 Skill 的案件會在下一次查案時更新原 session 權限；若建案時尚未記錄 repository，需新開案件才能啟用查詢。

有登錄 repository 的新案件會在案件的 `source/` checkout 保存建案版本及深度 50 的歷史。agent 可將 bash workdir 設為該目錄，直接使用 `git blame -L 40,45 HEAD -- src/demo.pl` 或 `git log -L 40,45:src/demo.pl HEAD` 追查指定行。舊案的淺層 checkout 若缺少歷史，可依回合提示執行 `prepare-history`，再以前述 Git 指令查詢傳回的目錄。該歷史目錄固定於建案 SHA，於回合結束時清除。

### 管理員即時監測

開啟「System Monitor」的 `/setting/monitor`。進行中的案件優先顯示本次請求的模型，待機時顯示共用預設模型。

- 「即時流向」每 4 秒讀取本機 Waitress 程序的查案登錄表和 SQLite，不會因監看而向 OpenCode 查詢對話。切到背景或按「暫停更新」會停止輪詢，查案會繼續。此設計適用於單一 Waitress 程序，無法彙整多個網站程序各自的執行中案件。
- 點主機篩選，點案件進入對話，點模型列出工作階段。多台主機使用同一個完整模型 ID 時合併顯示。沒有進行中案件時進入待機，靜態連線從各主機指向共用預設模型。只有篩選範圍內沒有案件時會標示「篩選後 0 件」。
- 每個工作階段的平均輸出速度採用本次 OpenCode 請求已回報的 output tokens 除以自送出以來的秒數，包含等待與工具執行時間。模型節點顯示這些平均值的合計。回報取決於既有查案頁面的進度同步與請求結果，資料不足顯示「—」，待機顯示 0。
- 「案件紀錄」與「用量分析」沿用台北時區的提問時間。模型以 assistant 回報為優先，缺少時使用當次請求指定值，兩者皆無時另列「未記錄模型」。歷史篩選只影響統計。每案 Token 中位數以完整用量計算，OpenCode 耗時取成功請求，單次請求若包含多個模型則不分攤耗時。
- 「3D 天際線」與「熱力圖」固定顯示截至今天近 365 天的每日用量，點有案件的日期可開啟當日明細。

升級時服務會在 SQLite 交易內自動加入用量欄位。既有案件可從案件紀錄取得主機，已刪除且缺少主機的舊紀錄只列入全部主機。歷史模型無法從目前的管理設定推定。

### 案件與帳號的 token 用量

展開案件標題可看到 OpenCode 已回報的 session 總用量。SQLite 的 `usage_questions` 每列代表使用者實際送出的一則提問，保存 Gitea ID、登入名稱、程式名稱和送出時間（Unix 秒）。`usage_prompts` 將原始請求和自動續查連到同一則提問。`usage_steps` 依案件與 assistant 訊息 ID 保存用量，重讀歷史時不會重複加總。刪案後保留這些統計欄位，其中不含訊息本文或附件。

以下 SQL 依帳號與模型統計提問次數與已回報 token。同一提問在各模型內只計一次，跨模型的提問次數不可直接相加。

```sql
WITH per_question AS (
    SELECT q.user_id, q.cid, q.question_id, COALESCE(s.model, p.model, '') AS model,
           SUM(s.total_tokens) AS tokens
    FROM usage_questions q
    LEFT JOIN usage_prompts p USING (cid, question_id)
    LEFT JOIN usage_steps s ON s.cid = p.cid AND s.prompt_id = p.prompt_id
    WHERE q.user_id IS NOT NULL
    GROUP BY q.user_id, q.cid, q.question_id, COALESCE(s.model, p.model, '')
)
SELECT user_id, model, COUNT(*) AS questions, SUM(tokens) AS reported_tokens
FROM per_question GROUP BY user_id, model;
```

舊案件展開或再次查案時會讀取仍保存在 OpenCode 的歷史。舊提問沿用資料庫的登入名稱，缺少的 Gitea ID 和時間保留為 NULL。無法唯一對應提問的歷史用量仍列入案件總和。

## 跨主機查案

網站、Gitea 登入、程式索引與 `cases.sqlite` 集中在網站主機。在各站點分別啟動 OpenCode，各自設定獨立的本機資料庫，並部署 `investigate-web`、所選模型與 Skills。各主機共用模型設定與探測結果，OpenCode session、工作區及 SSH 路徑仍依案件的執行主機分開。「Model & Agent」的主機分頁只切換查案指令預覽。「Skills」也依所選主機預覽。程式索引的 Skill 選項來自本機 OpenCode，建案時會向案件主機確認所選 Skill。

1. 遠端主機只需啟動 OpenCode。網站主機透過 SSH 使用遠端的 `python3` 和標準函式庫處理檔案，操作結束後程序即退出。遠端的 SSH 帳號應與 OpenCode 使用相同 UID，以便存取案件目錄。有設定 Gitea repository 的案件還需要遠端可執行 Git。
2. 在網站主機的 `config.yml` 以 `opencode.local_site` 設定本機顯示名稱（省略時為 `local`）。在 `opencode.ssh_sites` 下為每個遠端建立一個固定代號，如 `remote`。可用該項的 `name` 指定顯示名稱，省略時使用代號。各站顯示名稱須唯一。依範例填入 OpenCode URL 和 SSH 目的地。遠端需要 SSH 密碼時設定 `ssh_password`，留空時沿用 SSH key 或 agent。該站的 `username`、`password` 用於 OpenCode HTTP API。含密碼的設定檔請限服務帳號讀取。

   本機必須設定 `opencode.workspace_root`，各遠端分別設定 `opencode.ssh_sites.<代號>.workspace_root`。請預先在共享磁碟建立專用的實體目錄，填入絕對路徑，避免使用 symlink。建議由服務帳號擁有並設為 0750，群組或其他人可寫時須設 sticky bit。網站主機（遠端站點則為 SSH 目標）與對應的 OpenCode 主機必須以相同絕對路徑看到同一份檔案，請在兩端實測讀寫。缺少設定或路徑不可用時該站點無法查案，不會改用本機暫存目錄或其他站點設定。
   - 若遠端的非互動式 SSH 環境找不到 `python3`，在該站設定 `python: "/usr/local/python/3.9.10/bin/python3.9"`，換成遠端主機上實際可執行的絕對路徑。省略時沿用 `python3`。
   - 預設 `host_key_checking: strict`，使用網站服務帳號原有的 OpenSSH 信任設定，主機金鑰須事先登錄。
   - 設為 `host_key_checking: accept-new` 可在首次連線時信任並保存主機金鑰。預設檔案為網站主機的 `<server.state_dir>/ssh_known_hosts`。兩種模式都會拒絕已變更的金鑰，都可用 `known_hosts` 指定檔案。相對路徑以 `config.yml` 所在目錄為準。
   - 修改設定後重啟查案網站。若連線失敗，可在 `case-investigator.log` 查詢 SSH 目的地、操作與失敗原因。
3. 升級時沿用原本的 `server.state_dir`。啟動時在交易內為案件新增站點欄位，尚無站點欄位的舊案件歸屬本機，已有站點的案件保留原有對應，既有程式索引繼續使用。若遠端的程式是指向其他目錄的 symlink，管理員只需重新儲存該筆索引，即可記錄遠端的實體程式目錄並授予讀取權限。升級時保留現有 `ssh_sites` 的鍵及其對應的 OpenCode 資料庫。日後要更名，只改本機的 `local_site` 或遠端的 `name`，既有案件與程式索引會沿用原站點。

使用者報案時選擇執行主機並填寫該機上的絕對路徑。暫存空間、log、Gitea clone 與圖片附件均由該機處理。追問、查詢思考過程、終止與刪除都連回案件原站點。遠端 clone 須能從遠端主機存取設定的 Gitea 網址。
