# 200,000 项优化大计划（台账摘要与进度）

2026-12-31 启动。台账本体存本地 `~/workspace/homework-collector-200k/`
（20 分片 × 10,000 项，编号 1–200000），不进仓库以免臃肿影响 Actions；
本文件为仓库内索引/进度摘要。

## 台账构成（真实性边界）
- 位置池 393：AST 提取 core/app/tts 真实函数/类 + 界面文案 + 文件/测试环节
- 问题 40 类 × 场景 20 类；核心组合 393×40=15,720，矩阵展开 314,400，
  抽取 200,000 项，去重实测 200,000 唯一，覆盖位置 393/393、问题 40/40
- 明示：非 20 万个独立 bug，是核心组合的场景验收展开；执行按聚类推进

## 进度
| 轮次 | 日期 | 本轮完成 | 累计 | 剩余 | 验证 |
|---|---|---:|---:|---:|---|
| 第1轮 | 2026-12-31 | 66 | 66 | 199,934 | 本地 256 测试全过（235+21新增），Actions Windows 编 exe 验证见 Release |
| 第2轮 | 2026-12-31 | 56 | 122 | 199,878 | 本地 266 测试全过（+10新增），Actions Windows 编 exe 验证见 Release |
| 第3轮 | 2026-12-31 | 69 | 191 | 199,809 | 本地 278 测试全过（+12新增），Actions Windows 编 exe 验证见 Release |
| 第4轮 | 2026-12-31 | 120 | 311 | 199,689 | 本地 289 测试全过（+11新增）+自检9/9，Actions Windows 编 exe 验证见 Release |
| 第5轮 | 2026-12-31 | 132 | 443 | 199,557 | 本地 301 测试全过（+12新增）+自检9/9，Actions Windows 编 exe 验证见 Release |
| 第6轮 | 2026-12-31 | 134 | 577 | 199,423 | 本地 315 测试全过（+14新增）+自检9/9，Actions Windows 编 exe 验证见 Release |

计数口径：台账中「问题×本轮触及函数」命中的条目数；场景维度未逐一真机验证。

## 第1轮改动
- 搜索口语化：没交/交了/晚交别名、3组/三组简写、!未交 否定、未交|迟交 或
- 播报占位符：新增 {总人数}{迟交人数}{请假人数}{完成率}，未知占位符剥离不念花括号
- 文件名：COM1.txt 类保留名+扩展名改写，零宽字符清除
- 剪贴板未交名单：按组别自然序+学号稳定排序

## 第2轮改动（导入健壮性）
- 中文数字组别「第三组/三组/第十二组」识别并统一为「第3组」等（此前姓名/组别串位）
- 序号列「1.」「2、」「④」不再误作学号；11位手机号列忽略不作学号
- 「副组长」「☆」识别为组长
- 首行标题（如「一班名单」）跳过并提示，不再当成学生导入

## 第3轮改动（导出健壮性，实测复现后修复）
- 工作表名清洗 `sanitize_sheet_title`：组名「[红队]」按组导出 xlsx 此前 ValueError 崩溃
- 单元格剥非法控制字符/孤立代理项：历史/手改存档带入时 xlsx 抛 IllegalCharacterError、CSV 写盘 UnicodeEncodeError，此前整份导出失败
- 公式注入前导集扩到垂直制表/换页/BOM/零宽/不换行空格，堵 `\x0b=cmd`、BOM+`=cmd` 绕过；导出对账同口径清洗免误报
- 历史导出文件名只认合法 ISO 日期：「2026/12/31」「../../etc」不再进文件名（斜杠/路径穿越）
- xlsx 单格超 32767 字符截断，防 Excel 判文件损坏（CSV 不截）
- 计数口径明细：导出公式注入×spreadsheet_safe_cell 13 + 超长截断×write_rows_xlsx 16 + 路径×history_export_filename 12 + 导出对账×verify_export_rows 16 + 导出对账×verify_csv_export 12 = 69

## 第4轮改动（存档健壮性，实测复现后修复）
- 记事本另存的 UTF-8 BOM / GBK(ANSI) data.json 此前整档判损坏回示例名单；读档/备份恢复/启动自检统一 utf-8-sig→gb18030 兜底
- 中文状态「已交/请假/√/晚交/没交」手改存档此前清回未交，现 normalize_status 识别（未知仍回未交并报告）
- 学号 1.0/全角「０２」规范化并参与去重；组别「第三组」统一「第3组」且截断 30 字
- 班级名规范化后重名（如「一班」与「 一班 」）此前静默覆盖整班，现改存「一班（2）」并报告
- 场次日期带时间/斜杠格式取日期部分，不再改回今天；version 布尔值重置
- 计数口径明细：存档损坏×load_all_state 11 + restore_backup 10 + startup_self_check 8 + sanitize_state_data 9 + maybe_backup_state 11 + load_history 12 + load_profiles 13 + 状态不一致×_sanitize_students 12 + 学号规范化×_sanitize_students 11 + 分组边界×_sanitize_students 12 + 超长截断×_sanitize_students 11 = 120

## 第5轮改动（历史/周报/倒计时健壮性，实测复现后修复）
- 倒计时 `format_countdown/countdown_state/deadline_from`：NaN/None/字符串此前崩界面刷新，±inf 溢出；现清洗夹取 ±99:59:59
- 历史脏 stats（缺键/字符串/负数/合计不符）此前周报 KeyError、摘要显示 ?% 假交齐；现校验不过从 students 明细重算
- 历史中文状态「没交/晚交/√」此前导出全变未交、排行不计数、对比不认；现导出/排行/对比统一 normalize_status
- 周报/排行 days、摘要 limit、科目选项非字符串脏值防护
- 计数口径明细：空输入×format_countdown 13 + countdown_state 12 + deadline_from 10 + weekly_report_data 14 + pending_counts 13 + history_summary_text 13 + subject_options 10 + 存档损坏×_record_stats 15 + 状态不一致×history_export_rows 14 + _accumulate_pending 9 + compare_with_previous 9 = 132

## 第6轮改动（播报读法/状态入口/导入重复，实测复现后修复）
- 播报小数/百分比/区间：`2.5分钟`此前念成「2.五分钟」，现二点五分钟；85.5%→百分之八十五点五；第3-5组→第三至五组；年份/学号不动
- 播报清洗：布尔/NaN/inf 不再念 True/nan/inf，URL 与 emoji 不逐字合成；sanitize/split 的 max_chars 脏值（None/NaN/字符串/布尔）不再崩
- 中文数字脏值：number_to_chinese(True/None/NaN/3.9) 此前念「一/None/nan/三」，现回空串兜底；12.0/"12" 仍读十二
- 状态入口统一：set_all_status/set_group_status/RollCall.mark 认中文「已交/没交/√」（与存档/历史口径一致），点名仍拒未交
- 导入预览：新名单内部学号重复此前不报（导入后点名串人），现 duplicate_ids 明示；suggest_group_plan/import_preview_text 脏参数不再崩
- 计数口径明细：播报占位符×spoken_number_text 14 + sanitize_tts_text 15 + 空输入×split_tts_segments 14 + number_to_chinese 10 + 状态不一致×set_all_status 18 + set_group_status 13 + RollCall 12 + 分组边界×suggest_group_plan 11 + 导入冲突×import_preview 13 + 空输入×import_preview_text 14 = 134
