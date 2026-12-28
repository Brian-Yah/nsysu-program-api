# Development and operations

## Pipeline

`fetch` 動態解析四張學程表；`full` 再下載公開 PDF、計算 binary hash、用 pypdf 原生取字、對低品質文件標記 OCR 待辦、產生 extracted candidates、報告及 static API。OCR optional dependencies 存在，但排程不會因沒有 OCR 或模型 key 失敗。

PDF 文字與表格擷取套件使用精確版本 pin，且每筆來源保存 `extractor_versions`。更新 pypdf 或 pdfplumber 時必須另開資料維護 PR、全量比較 binary/text hash，避免把工具輸出差異誤報為官方資料異動。

Parser 會把「至多採認 N 科」「N 擇一」「至少擇一」「任選 N 門」「每一學程科目僅採計一門」「學程科目應選 N 門」及「不得重複計入」轉成對應 constraints，並處理備註欄、合併儲存格、跨頁欄數變化與表格 entry 別名。「至少擇一」只能產生 `min_entries: 1`，不得自行推導上限；無正式上限時 `max_entries` 必須為 `null`。修改這段邏輯時須以 `extract-cache` 對全部 PDF 重抽，確認 constraint 所列課名、entry ID 與學程科目都存在於同版 `course_catalog`，且不得僅手改發布 JSON。

全量重抽後還須掃描所有 selected PDF version 的規則關鍵字，確認沒有明文規則缺少 constraint；`compound_rows_needing_review` 必須逐列檢視。`option_count_matches: false` 可以保留，但必須是官方宣告數與實際表列數的真實差異。

```bash
python -m nsysu_program_api.cli --root . --academic-version 115-1 fetch
python -m nsysu_program_api.cli --root . --academic-version 115-1 full
python -m nsysu_program_api.cli --root . build
python -m nsysu_program_api.cli --root . diff old.json new.json --output reports/diff.json
python -m nsysu_program_api.cli --root . --entry-year 115 graduation-fetch
python -m nsysu_program_api.cli --root . --entry-year 115 graduation-build
python -m nsysu_program_api.cli --root . --entry-year 113 graduation-rules-fetch
python -m nsysu_program_api.cli --root . graduation-rules-build
```

先比較 URL、binary hash、normalized text hash，再審閱 extracted course/rule 差異。semantic diff 區分 catalog metadata 與內容 hash；PDF binary 變但 normalized text 不變時可判為版面／metadata 變動候選，仍保留證據。

`graduation-fetch` 從公開必修科目表枚舉 `B` 開頭的學士班代碼，逐系讀取最低畢業學分；0 學分及該年度無表的舊制代碼只進 unavailable 清單。`graduation-build` 產生年度、latest、全量及單系端點，並清除單系目錄中已失效的舊 JSON。

`graduation-rules-fetch` 從校方正式必修科目表依入學年度建立系所層候選規則，保留既有人工整理檔，不以自動結果覆寫。表格可安全確認的課名、學分、建議年級學期及分組應選數會結構化；修課規定、備註、合併欄位歧義及無該年度表格的系所均保留為 `manual_review_required`。`graduation-rules-build` 不連網，只將 `data/graduation-rules/` 建成 GitHub Pages 靜態 JSON，並複製兩份 schema。不得從當學期開課目錄反推規則；無正式證據的欄位應為 `null`，並以具體的 `manual_review_rules` 說明缺少什麼、為何不能自動判定及如何完成人工確認。

## GitHub Actions and Pages

1. 將 workflow 合併到預設分支，在 Settings → Pages 選 GitHub Actions。CI、抓取及驗證只用 `contents: read`。只有來源巡檢的獨立 publish job 需要 `contents: write`，它只接受本次測試通過的指定 JSON 路徑，不執行下載的程式，不強制推送。若分支保護不允許 Actions 寫入，請保留保護，改由維護者在維護分支跑同一套檢查、送 PR。
2. Scheduled source check 每週一臺灣時間 10:17 自動執行；手動 Run workflow 預設僅試跑。CLI 等價命令為 `python -m nsysu_program_api.cli --root . programs-sync`。只有在乾淨、可丟棄的工作樹才加 `--apply`；不可指定更早的學期。上、下學期自動判定，暑期需明確指定，例如 `--academic-version 115-S` 放在子命令前。未指定學期的離線 `build` 依 manifest 重建已發布版本。
3. 查看保留 30 天的 source-check artifact。按 `diff` 看原始差異，按 `held`、`reasons` 查暫緩的學程，`updates` 是排除暫緩後的候選數量。`unchanged` 不寫檔，`candidate` 只試跑，`updated` 表示已在暫存工作樹寫入，仍需驗證、測試及推送成功。`review_required` 或抓取失敗不會推送。手動審核須核對官方文件、課表及審核證據，必要時在維護分支更新 registry、override 與 audit，切勿複製舊 approval 到已改動的文件。手動修正同學期時須先提高來源 catalog 的 `data_revision`，再 build、validate、pytest，將自動產生的前版快照一併送審。
4. 排程沿用週一 11:41 的 graduation-rules-sync 合併部署，避免舊的畢業資料覆蓋線上版本；手動取消 dry run 且成功寫入則直接呼叫同一流程。若 Pages 失敗或排程延遲，修正後重跑 **Sync and deploy graduation rules API** 並核對線上 manifest 與學期 catalog。Pages 需 `pages: write`、`id-token: write`。程式碼或快照進 Git 不代表 Pages 已部署。
5. ClearGrad 主站按 manifest 取得新版；公開靜態頁由 ClearGrad 的 Program catalog refresh 另行偵測更新。Vercel Hook 只設定在 ClearGrad，不放在此 API 專案。

### 學程文件與生效日

- [115-1 r8 來源覆核](../reports/program-review-115-1-r8.md) 列出新版 PDF、公告與既有快照的差異。巡檢沿用未變更的 0.4.0 抽取證據，變更內容用新版解析。調整解析器時須重新評估可相容的版本，禁止改寫舊證據的 parser version。
- `carry_forward` 必須指向原始受稽核版本與快照摘要，不要隨每次 build 重新鎖定 latest。原始候選集、樣本或快照驗證失敗時停止；逐筆證據不一致時撤下舊的 AI 認可。人工審核仍須獨立進行。
- 學程停收以臺灣時間判斷；核准門檻依學期判斷。即使 PDF 未變也要重算已公告的日期。巡檢僅允許符合原公告的狀態變更或符合已存時程的總學分變更。若出現新公告或其他規則異動，須另外查證。測試入口：`tests/test_program_patrol.py`、`tests/test_published_rules.py`。

## AI structured output

一般模型產生、但未經稽核的 AI output 不會進 published。新增 provider adapter 時須：以環境變數讀 provider、model、key；把 program schema 的 rule 子結構作 structured-output JSON Schema；本地再次驗證；保存模型名稱、prompt/parser version、信心與 warnings；輸出只進 `data/extracted`。

`ai_approved` 是另一條 fail-closed 流程，只適用於 deterministic parser 判定為無任選、互斥、上限、溢出、人工條件或來源衝突的普通邏輯集合。`data/ai-review/{academic_version}.json` 必須鎖定完整候選集合 hash 與三份隨機 PDF 樣本；來源、parser 結果或候選集合一變即停止 build，不能自動延用舊抽查。
