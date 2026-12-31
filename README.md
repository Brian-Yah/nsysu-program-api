# nsysu-program-api

國立中山大學學程、各學系最低畢業學分與畢業規則的非官方、可版本化靜態 JSON API。專案抓取校方公開總表、PDF 與必修科目表，保存來源雜湊；學程規則經人工審核後才可標為 `approved`。

> **重要聲明：本專案不是國立中山大學官方服務。**資料來自校方公開頁面與文件；畢業與學程認定仍以校方審查為準。使用者應逐筆查看官方來源、academic version 與 review status。程式碼採 MIT License，不表示校方原始 PDF 或其內容採相同授權。

## 同步健康檢查

`API sync health` 每天檢查學程來源與畢業規則兩個每週排程，並核對公開 API 的學程數和畢業規則索引。任何一個排程停用、超過 9 天未成功，或資料無法讀取、驗證失敗時，會開立一張 GitHub Issue 並指派給儲存庫擁有者。恢復後自動關閉該通知。

首次檢查及此後每滿 30 天，排程會在預設分支更新 `maintenance/sync-health.json`。本機可登入 GitHub CLI 後執行 `python src/nsysu_program_api/sync_health.py` 唯讀試跑。若 GitHub 暫停全部排程，需在 Actions 重新啟用兩個同步流程與健康檢查。

## 快速開始

需要 Python 3.11+。本機執行：

```bash
python -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q && ruff check .
python -m nsysu_program_api.cli --root . programs-sync  # 連線試跑，不寫入
python scripts/validate.py
```

設定 `NSYSU_API_USER_AGENT` 為含 repository 或聯絡方式的識別字串。下載器有 timeout、重試、指數 backoff 及請求間隔；PDF 只存於被 Git 忽略的 content-addressed `cache/`。

## 學程自動巡檢

預設分支上的 Scheduled source check 每週一臺灣時間 10:17 檢查校方總表及所有修習規定 PDF。學期自動切換（8–1 月上學期、2–7 月下學期），校方文件採用的版本另見 `selected_pdf_academic_version`。只換學期、抓取時間或排序不會發版。

同學期有通過驗證的變更才遞增 `data_revision`；跨學期首次更新從 1 開始。已核准文件變更、課程減少、停收公告或規則變更等項目會留在舊版，請查看 Actions 報告中的 `held` 與 `reasons`。來源不完整、身分對不上或驗證失敗則整批不發布。新舊版操作與部署權限見 [維護流程](docs/DEVELOPMENT.md#github-actions-and-pages)。

## API

公開入口位於 `api/v1/`：

- `manifest.json`：schema 與最新 academic version。
- `latest/programs.json`：方便瀏覽的最新資料；正式整合不應盲目追隨。
- `semesters/115-1/programs.json`：固定學期完整 catalog。
- `semesters/115-1/revisions/7/programs.json`：同學期第 7 版被新版取代後的不可覆寫快照（範例）；目前版仍從該學期的 `programs.json` 取得。
- `semesters/115-1/program-index.json`：精簡索引。
- `programs/{program_id}/index.json`：單一學程與版本清單。
- `programs/{program_id}/versions/115-1.json`：指定學程版本。
- `schemas/program.schema.json`：JSON Schema。
- `policies/program-requirements.json`：校級學程通用規定及來源版本。
- `schemas/institutional-policy.schema.json`：校級通用規定 Schema。
- `graduation-requirements/index.json`：最低畢業學分資料集索引。
- `graduation-requirements/latest/bachelor.json`：最新入學年度全部學士班。
- `graduation-requirements/{entry_year}/bachelor/{department_code}.json`：112 起指定入學年度與系所的最低畢業學分。
- `schemas/graduation-requirement.schema.json`：單一系所畢業學分 Schema。
- `graduation-rules/common/112.json`：112 學年度入學者的校級共同畢業規則。
- `graduation-rules/common/113-plus.json`：113 學年度起入學者的校級共同畢業規則。
- `graduation-rules/{entry_year}/bachelor/{department_code}.json`：112 起各入學年度與系所的畢業規則。
- `schemas/graduation-common-rule.schema.json`：校級共同畢業規則 Schema。
- `schemas/graduation-department-rule.schema.json`：系所畢業規則 Schema。

```bash
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/manifest.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/semesters/115-1/programs.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/policies/program-requirements.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/graduation-requirements/115/bachelor/B4020.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/graduation-rules/common/112.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/graduation-rules/common/113-plus.json
curl -fsSL https://brian-yah.github.io/nsysu-program-api/api/v1/graduation-rules/115/bachelor/B2040.json
```

回應 envelope：

```json
{
  "schema_version": "1.3",
  "academic_version": "115-1",
  "data_revision": 7,
  "retrieved_at": "2026-08-15T00:00:00Z",
  "programs": []
}
```

`source`、`extracted`、`reviewed`、`published` 分層保存。機器或 AI 擷取結果只進入 `extracted`；人工修正寫入 `data/reviewed/{academic_version}/{program_id}.json`，並鎖定 PDF binary hash、文字 hash、所選 PDF 版本、parser version 與 course catalog hash。任一值不符時 build 會中止，避免新版文件或解析器誤套舊規則；`published` 是建置產物，不可直接編輯。只有完整、第一與第二位不同 reviewer 都覆核的紀錄可改成 `approved`。

## 版本與 consumer 整合

`schema_version` 管 API 結構，`academic_version` 使用 `115-1`／`115-2`／`115-S`，`data_revision` 表示同學期資料修正。新學期新增目錄，絕不覆寫舊版。`program-id-registry.json` 是更名時維持 ID 的人工 registry；更名前先把新名稱 mapping 到舊 ID。

ClearGrad 或其他 consumer 應固定 academic version 或 release、檢查 manifest/schema version、在自己的 CDN 或本地快取，且先審核差異再更新。`latest` 不是核准訊號。`review_status` 的 `ai_approved`（UI 可顯示 `AI-Approved`）只用於沒有任選、互斥、上限、溢出、人工條件或衝突的普通學程，且候選集合與 3 份隨機 PDF 抽查均以 hash 鎖定；它不等同雙人覆核的 `approved`。遇到 `needs_review`，UI 應顯示「需人工確認」，不得宣稱學生不符合。

`structured_requirements` 會分開保存最低完成門檻、官方宣告的課程池、分類學分、entry 任選、課程互斥、命名領域、不可重複採計、人工驗證條件及官方來源衝突。consumer 應優先讀 `completion_summary`、`credit_constraints` 與各 selection constraints；`core_credits_text_value` 僅為相容舊版的最低核心學分 mirror，已標示 deprecated。STREAM 的核心課程池 15 學分與最低核心 3 學分不再混用；海洋天然物的課程池 31 學分與完成門檻 12 學分亦分欄保存。

每筆學程的 `institutional_policy_ids` 會連結校級通用規定。整合學程至少 15 學分且有 6 學分不得屬於本系所、雙主修或輔系；微學程相對門檻為 9／3 學分；學系（所）專業學程至少 15 學分、專業模組至少 9 學分，跨院修讀學士班學生以跨院選修抵免的其他學分至多 6 學分。build 只在個別 PDF 缺漏或較寬鬆時補入校級限制；若 PDF 有更高門檻，保留較高門檻而不重複產生同語意 constraint。

`completion_summary.model_status` 只有在 `complete` 時才能單獨用於自動判定。`ai_approved` 的普通規則模型可為 `complete`，但 consumer 仍可依產品風險政策要求人工 `approved`。`partial` 表示仍有 `manual_requirements` 或尚待目標式審核；`conflicted` 表示官方文件本身有未解衝突，此時相應 minimum 為 `null`，UI 必須顯示「需人工確認」。AI 聯盟五學程另保存五向度各至少一門、總學分 15、TAICA 證明的系外 9／聯盟課程 8 學分門檻，以及認抵上限。

抽樣稽核保存在 `data/ai-review/115-1.json`。使用 `carry_forward` 時，先驗證原始快照、候選集合與樣本，再逐筆比對證據。舊快照不可信時中止建置；證據改變或未入選的學程不沿用原認可。待審項目輸出到 `reports/manual-review-115-1.json`。

[115-1 第 8 修訂核對表](reports/program-review-115-1-r8.md) 說明本次文件異動。若有 `approval_credit_schedule`，請以學生「核准修習學期」判定學分門檻；`applications_close_on` 是停止受理新申請的日期，不取消原修習資格。課程列的 `credit_value_kind: counting_cap` 表示採計上限，應按實得學分採計，不能直接累加上限。

`manual_requirements.requirement_context` 區分 `program_completion`、`certificate`、`credit_recognition` 與 `program_application`。證書、抵免或申請程序不得反向阻擋一般學程完成；consumer 只在對應情境才評估該 context。`completion_summary` 另列各類人工規則旗標，避免把「可申請抵免」誤當每位學生都必須完成的條件。

consumer 應以唯一的 `catalog_entry_id`、`requirement_label`、`program_course_name_snapshot` 與 constraint 內的穩定 ID 計算，不能只累加畫面上的全部課程。同一表格項目的替代課另以 `catalog_entry_group_id` 連結，不能把共用群組誤判成重複課程。`max_entries: null` 只代表沒有修課上限；若同時有 `max_entries_counted_for_requirement` 與 `excess_credit_destination`，額外課仍可修，但只能流向指定的核心／選修／學程總學分桶。

全量稽核可執行 `python scripts/audit_program_rules.py --strict` 與 `python scripts/audit_special_rule_coverage.py --strict`。前者檢查校級門檻、重複 constraint／課程 ID、孤立等價組與模糊人工說明；後者反查所選 PDF 版本內任選、上限、互斥、溢出、條件與學年例外是否至少有對應結構化規則。

若 `option_count_matches` 為 `false`，表示 PDF 宣告的選項數與實際表列數不一致；consumer 應保留全部表列課程並提示人工確認，不得自行刪除選項。

初次設定最低畢業學分時，consumer 應以「入學年度＋學制＋校方系所代碼」查詢。例如 `B4020` 是資訊管理學系；115 學年度端點回傳 `minimum_graduation_credits: 135`。索引的 `latest_entry_academic_year` 只適用當年度新生，舊生必須使用自己的入學年度。若查無系所或來源暫時不可用，UI 應要求使用者確認或手動輸入，不得靜默回退成 128。

畢業規則 API 與上述最低學分 API 分離：前者保存校級共同要求、必修課、建議年級學期、替代課、N 選 M、跨分類條件、先修、不可重複採計、特殊入學加修及人工審核條件。目前依官方入學年度選單提供 112–115，並以官方組織沿革排除尚未成立或已停招的年度／系所組合；有效數量依序為 25、26、28、28。每週會自動偵測新年度並更新。規則只採正式課程結構或修業文件；當學期課表不得用來推定畢業規則。官方文件未確認的課名、學分、門檻或動態資格一律保留 `null` 或 `manual_review_required`，consumer 不得把它當成已自動通過。112 入學者引用 `common/112.json`，113 起引用 `common/113-plus.json`，兩版獨立建模，避免跨年度誤套。

## 完成度 evaluator

`evaluator.py` 支援 `all_of`、`any_of`、`course_set`、aliases、已修／修課中／缺少、不重複採計及 `manual_review` 傳播。Schema 亦保留最低／最高學分、至少門數、跨系院學分、學生系所條件與召集人核准欄位。這是規則模型的參考實作，不取代校方判定。

詳見 [DATA_SOURCES.md](DATA_SOURCES.md)、[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)、[docs/REVIEW.md](docs/REVIEW.md)、[docs/SCHEMA.md](docs/SCHEMA.md) 與 [DISCLAIMER.md](DISCLAIMER.md)。
