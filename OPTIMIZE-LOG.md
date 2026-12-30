# 科代表收作业助手 — 100 轮优化日志

基线（2026-12-29 优化开始前实测）：现有代码 app.py/core.py/tts.py，单元测试 17 个全部通过（Linux 云端无头）。
规则：每轮一个具体改进点，定位问题 → 改代码 → 补测试 → 跑测试 → 本日志记一行。GUI 显示/全屏覆盖任务栏/Windows 播报/exe 打包无法在 Linux 真机验证，只用逻辑层+自动化测试覆盖并标注未真机验证。
优先级：真实教室可用性 > 健壮性/边界 > 性能 > 界面体验 > 代码质量。

| 轮次 | 改进点 | 验证结果 |
|---|---|---|
| 第1轮 | 误触撤销：core.StatusHistory 状态快照栈（去重/上限50/删人后忽略），app 接线撤销按钮+Ctrl+Z，点名/全选/警示屏勾掉/新建场次前自动存快照，导入/恢复名单清栈 | 新增3测试全过（恢复/空栈去重上限/删人忽略），py_compile通过；GUI按钮未真机验证 |
| 第2轮 | 整组标记/取消：core.list_groups+set_group_status（请假/免交不被整组覆盖、返回实际改变人数），app 加组别下拉+整组已交/未交按钮并接撤销栈 | 新增3测试全过（组别顺序/未分组、跳过请假、整组取消与非法状态）；GUI下拉未真机验证 |
| 第3轮 | 名单排序：core.sort_students 学号/组别/状态(未交优先)/姓名，自然序（2<10、第2组<第10组），不改原顺序；app 加排序下拉 | 新增3测试全过（自然序、组别/状态序、姓名序与未知模式回退）；GUI下拉未真机验证 |
| 第4轮 | 搜索升级：多关键词 AND 组合（姓名/学号/组别子串+状态词未交/已交/请假/免交+「组长」，全角空格兼容），单关键词行为不变；app 搜索框加组合提示 | 新增3测试全过（组合/状态词组长词/旧行为兼容），原搜索测试仍过；GUI未真机验证 |
| 第5轮 | 新建场次防误触：core.new_session_message 显示当前已交/未交/请假人数与撤销提示（无记录时文案不同），reset_for_new_session 返回重置人数；app 确认框用新文案、重置前存撤销快照 | 新增3测试全过（文案含人数与Ctrl+Z、无记录文案、重置后撤销恢复）；确认框GUI未真机验证 |
| 第6轮 | 催交播报文案：core.build_reminder_text 默认文案自动追加未交人数与名单、支持{未交人数}{未交名单}{科目}{作业}等占位符、名单超10人截断、交齐播报感谢；app speak 接线、设置加占位符提示 | 新增3测试全过（默认追加/占位符与自定义原样/交齐与截断）；实际播报声音未真机验证 |
| 第7轮 | 一键开始收作业：core.start_collection_plan 纯逻辑计划（有未交→警示+播报，交齐→只播报不开警示），app 加绿色按钮+F7 执行计划 | 新增3测试全过（未交联动/交齐不警示/自定义模板）；全屏与播报实际效果未真机验证 |
| 第8轮 | 迟交标记：新增第四状态 late（点击循环未交→已交→迟交→请假），计入完成率但单独统计，导出标「迟交」、不进未交名单/催交名单、整组操作不覆盖、搜索词「迟交」；app 迟交橙色+统计显示 | 新增3测试全过（统计恒等式与完成率/各处不算未交/循环持久化整组跳过），原17测试同步更新循环期望后全过；GUI颜色未真机验证 |
| 第9轮 | 组长催交清单：core.leader_checklist_text 按组点名组长列未交人数、交齐标✓、请假单列不催、迟交算交齐、无组长/未分组有兜底文案；app 加一键复制按钮 | 新增2测试全过（分组清单文案、无组长兜底）；剪贴板实际粘贴未真机验证 |
| 第10轮 | 重做+快捷键映射：StatusHistory 加重做栈（新操作清重做），core.shortcut_action 纯逻辑映射（F5/F6/F7/Esc/Ctrl+E/Z/Y/Shift+Z/Shift+C，普通Ctrl+C不拦截）；app 改统一按键分发+重做按钮 | 新增3测试全过（撤销重做往返/新操作清重做/映射全表），第1轮撤销测试仍过；实际按键手感未真机验证 |
| 第11轮 | 历史场次保存与查看：core.make_history_record/append_history（同场覆盖防重复、上限200）/history_summary_text/load_history，save_state 存 history 且旧 data.json 无字段兼容；app 新建场次重置前自动存档+历史场次按钮查看 | 新增3测试全过（快照/去重上限/旧文件兼容往返），py_compile通过；历史窗口GUI未真机验证 |
| 第12轮 | 多次未交统计：core.pending_counts（近N天窗口/按学号聚合/迟交次序/坏日期跳过）+frequent_pending_text 本周未交排行，app 历史窗口附带显示 | 新增2测试全过（窗口过滤与排行、空记录与坏日期），py_compile通过；历史窗口GUI未真机验证 |
| 第13轮 | 常用科目模板：core.SUBJECT_TEMPLATES/subject_options（历史科目按频次补后）/apply_subject_template（作业名为默认值才自动换、手写不覆盖），app 科目改下拉选择自动套模板 | 新增2测试全过（选项顺序、模板套用与手写保护），py_compile通过；下拉GUI未真机验证 |
| 第14轮 | 多班级数据隔离：core.switch_class/snapshot_profile/restore_profile（深拷贝隔离、新班示例名单、坏存档容错）+profiles 持久化兼容旧文件，app 班级下拉+切换/新建班级 | 新增2测试全过（双向切换不串扰、名称规范化与旧文件兼容），py_compile通过；切换GUI未真机验证 |
| 第15轮 | 复制上一场设置：core.next_session/increment_homework_name（阿拉伯数字与中文数字递增、年份不动、无数字不变），app 新建场次确认框预告新场次名并自动套用 | 新增2测试全过（数字递增、中文课次递增与场次复制），py_compile通过；确认框GUI未真机验证 |
| 第16轮 | 收作业倒计时：core.format_countdown/countdown_state（normal/warning/urgent/overdue 四阶段）/deadline_from（分钟夹取防误填），app 分钟输入+开始/取消+到点自动播报停表 | 新增2测试全过（格式、四阶段与夹取），py_compile通过；定时刷新与到点播报未真机验证 |
| 第17轮 | 未交名单图片导出：core.pending_card_layout 数据准备层（标题/网格/尺寸纯计算）+render_pending_png（Pillow 可选、微软雅黑优先、未装抛降级说明不引入新依赖），app 导出未交图片按钮+未装时降级复制文本 | 新增2测试全过（布局数学与空状态、云端 Pillow 实际生成 PNG 文件头校验），py_compile通过；Windows 中文字体渲染未真机验证 |
| 第18轮 | 按组进度百分比：core.group_progress/group_progress_text（迟交算完成、请假扣分母、整组请假记100%、交齐标✓），app 统计区改为按组完成率显示 | 新增2测试全过（进度数学、文本与空名单），py_compile通过；统计区GUI未真机验证 |
| 第19轮 | 点名模式：core.RollCall 逐个轮播未交队列（标记前进/跳过排队尾/被删或已勾自动跳过/进度文案），app 点名窗口大字姓名+已交/迟交/请假/跳过/念名字 | 新增2测试全过（标记跳过流程、删除与非法状态容错），py_compile通过；点名窗口与念名字播报未真机验证 |
| 第20轮 | 与上一场对比：core.compare_with_previous/compare_text（同科目最近一场、排除本场存档、完成率百分点变化、进步/退步/连续未交按学号对人），app 历史窗口顶部显示对比 | 新增2测试全过（对比数学与名单、无历史与自存档排除），py_compile通过；历史窗口GUI未真机验证 |
| 第21轮 | 编码探测增强：core.decode_roster_bytes 识别 UTF-16/32（带/不带BOM靠零字节特征）、UTF-8 BOM、GBK/GB18030，误选二进制文件拒绝并说明；read_roster_file 接线（此前 UTF-16 名单直接导入失败） | 新增3测试全过（六种编码往返、二进制垃圾拒绝、空文件）；GUI文件选择未真机验证 |
| 第22轮 | 分隔符自动识别：core.detect_delimiter 按覆盖行数打分识别逗号/全角逗号/制表符（Excel粘贴）/分号/全角分号/竖线，csv模块解析保引号内分隔符，无分隔符按空格切多列 | 新增3测试全过（六种分隔符、Excel粘贴带表头+引号、空格多列），原导入测试仍过；GUI未真机验证 |
| 第23轮 | 姓名清洗：core.clean_name 剥序号前缀（1./2、/（3）/[4]/5)）、去零宽/BOM等不可见字符、全角空格不再把姓名拆列、中文名内空格去除而外文名保留；Student构造与手动添加统一清洗 | 新增3测试全过（序号前缀、全角/不可见、添加清洗与空名拒绝），全量测试仍过；GUI未真机验证 |
| 第24轮 | 学号规范化：core.normalize_student_id 把 Excel 浮点学号1.0/全角数字/带空格统一补零为01，长学号不截断、字母学号保留；导入/手动添加入口走规范化（Student本身不改旧学号保历史对人） | 新增3测试全过（浮点全角空格、导入规范化、旧学号不改写与添加规范化），全量仍过；GUI未真机验证 |
| 第25轮 | 重复学号处理：导入时学号全局唯一，显式重复后者自动换新号并报告、缺号自动编号避开已用号（防撤销/点名/历史按学号串人）；同名不同人保留并提示；手动添加重复学号直接拒绝 | 新增3测试全过（重复换号、自动避号与同名保留、添加拒绝），全量仍过；GUI未真机验证 |
| 第26轮 | 列识别增强：表头别名扩充（序号/座号/学生姓名/所在小组/职务等，职务列认组长/组员/√）；无表头按单元格长相识别列序（姓名,组别,组长等不再误判）；组别规范化「1/1组/第1」统一第1组 | 新增3测试全过（列序识别、表头别名职务列、组别规范化），全量仍过；GUI未真机验证 |
| 第27轮 | 无组别自动分组：core.suggest_group_plan 给方案预览、auto_group_students 按每组约7人分组（已有组别不动、新组号接续、每组第一人任组长）；app 导入时未分组≥8人询问是否自动分组 | 新增3测试全过（方案与分组、已有组不动、已分组无操作与组大小夹取），全量仍过；导入确认框GUI未真机验证 |
| 第28轮 | 导入预览与冲突报告：core.import_preview/import_preview_text 替换前报告人数变化、学号冲突、姓名学号不一致、新增/消失姓名、未分组数；app 导入确认框改用报告文案防导错班 | 新增3测试全过（冲突检出、干净导入文案、空现名单），全量仍过；确认框GUI未真机验证 |
| 第29轮 | 超大名单防护：导入>120人提醒可能导错文件、>500人截断并明说（防几千按钮卡死教室电脑）、解析提示封顶50条超出汇总 | 新增3测试全过（600人截断且学号唯一、150人提醒不截断、提示封顶），全量仍过；大名单GUI渲染未真机验证 |
| 第30轮 | 极端统计：core.stats_state 区分空名单/全员请假/真交齐/收取中，空名单与全员请假不再误报「全部交齐」；一键开始收作业对空名单不开警示不播报、全员请假播报无需收作业；app 统计区与播报接线 | 新增3测试全过（四种状态判定、开始计划极端情况、统计恒等式），全量仍过；GUI与播报未真机验证 |
| 第31轮 | 原子写入加固：core.atomic_write_text 同目录唯一临时文件（防多开撞固定名.tmp）+flush/fsync+os.replace+目录fsync尽力而为，失败清理临时文件且旧文件原样保留，父目录自动建；save_state 改走它 | 新增2测试全过（深层目录创建无残留、注入replace失败旧内容完好无临时残留）；断电实测无法在云端做，未真机验证 |
| 第32轮 | 自动备份轮换：core.maybe_backup_state/list_backups 保存前把旧档备份到 backups/data-时间戳.json，节流10分钟（按文件名时间戳判断）、保留最近5份、损坏档不备份防挤掉好备份、备份失败不阻断保存；save_state 默认启用 | 新增2测试全过（轮换保留3份最新在前+节流跳过、损坏档不备份且保存照常）；GUI未涉及 |
| 第33轮 | 备份恢复：core.restore_backup 校验备份合法（dict+students列表）才原子覆盖、覆盖前给当前档留备份；load_state 主档损坏时自动从最新可用备份救真实名单并警告，app 设置里加「从最近备份恢复数据」入口 | 新增2测试全过（损坏主档恢复真实名单与状态、坏备份拒绝且主档不动），原损坏回示例测试仍过；设置按钮GUI未真机验证 |
| 第34轮 | 存档自愈：core.sanitize_state_data 逐项校验修复（无效学生记录丢弃、学号缺失/重复重编号、非法状态改未交、is_leader字符串"false"正确解析、session类型/坏日期、history/profiles类型与班级存档去重），load_state/load_history/load_profiles/restore_profile 统一走它并在警告里报告修复项；旧档缺可选字段不算损坏 | 新增2测试全过（脏存档全项自愈+报告、旧档无警告），全量测试仍过；GUI警告框未真机验证 |
| 第35轮 | 设置夹取：clamp_flash_hz/clamp_tts_rate/clamp_countdown_minutes 统一处理NaN（此前NaN闪烁变上限2Hz、NaN倒计时变120分钟）、±inf、字符串数字、布尔；Settings构造校验flash_enabled字符串、文案截断200字、音色格式、导出目录类型，Session构造修正类型/空值/坏日期；app设置保存走clamp | 新增2测试全过（NaN/inf/乱填夹取、Settings与Session构造自愈），全量仍过；无音量设置项故未涉及 |
| 第36轮 | 写入失败降级：core.save_state_with_fallback 主目录只读/占用时自动改存备用目录并返回说明（拷回/移目录指引），两处都失败不抛异常并提示勿关程序先导出；app save() 接线、降级后本次运行切备用路径并返回成败 | 新增2测试全过（主路径被目录占用降级成功且可读回、双失败报告不崩+主路径正常不降级）；真实只读目录/权限弹窗未真机验证 |
| 第37轮 | 多开冲突提示：core.acquire/heartbeat/release_instance_lock 锁文件(pid+心跳)，另一实例心跳新鲜(<120s)报冲突且不抢锁、过期/损坏锁接管、只释放自己的锁；app 启动检测警告+30秒心跳+退出释放（冲突仍允许继续用不锁死） | 新增2测试全过（第二实例冲突/心跳续命/过期接管、只释放自己的锁/坏锁接管）；双窗口GUI警告未真机验证 |
| 第38轮 | 异常日志：core.append_error_log 带时间戳追加 app.log、超256KB轮换保留3份、多行压一行、写失败永不抛异常；app 把数据修复警告/多开冲突/保存降级与失败都记日志 | 新增2测试全过（80条触发轮换只留.1/.2且最新在主日志、日志路径被占用返回False不崩）；GUI未涉及 |
| 第39轮 | 启动自检：core.startup_self_check 查数据/备份/语音缓存目录可写性（探针文件）、存档可解析（损坏时报备份份数）、磁盘剩余<50MB警告，汇总成一句话；app 启动运行、有问题记日志+状态栏提示 | 新增2测试全过（首次/健康全过5项、损坏存档与不可写目录被报出）；真实教室电脑磁盘/权限未真机验证 |
| 第40轮 | 退出保护：core.DirtyTracker 脏标记+exit_decision（不脏/保存成功直接关，脏且保存失败必须确认并提示先导出）；app save() 维护脏标记且异常不崩界面，_on_close 先保存决策、取消退出留在界面 | 新增2测试全过（决策表全组合、双路保存失败保持脏并要求确认），全量117测试过；关窗确认框GUI未真机验证 |
| 第41轮 | 闪烁节律逻辑层：core.flash_schedule 频率→周期/亮暗时长/相位颜色（≤2Hz硬上限半周期≥250ms、静态恒亮红、按绝对时间算相位防漂移）；app 改走它并修定时器id触发后不清导致闪烁停了重启不了 | 新增2测试全过（节律与99Hz夹取、静态与相位），全量过；全屏闪烁实际观感未真机验证 |
| 第42轮 | 警示屏布局自适应+分页轮播：core.alert_layout 按人数/屏尺寸算列数字号（此前固定6列18号，50人未交在1366×768溢出点不到）、alert_page_range页码夹取、AlertPager每6秒翻页循环；app 按屏幕尺寸渲染+页码提示 | 新增2测试全过（布局不溢出、轮播循环与勾掉后夹页），全量过；投影实际显示未真机验证 |
| 第43轮 | 警示超时逻辑：core.alert_timeout_state 交齐庆祝屏8秒自动关闭带倒计时提示、还有未交绝不强关只在开满5分钟给提醒；app 每秒tick接线（顺带修opened_at=0被当未设置的bug，测试抓出） | 新增2测试全过（庆祝倒计时关闭、未交只提醒不强关），全量过；自动关闭GUI未真机验证 |
| 第44轮 | 警示视图状态机：core.alert_view_state 四模式empty/all_excused/celebration/alert（此前空名单/全员请假也误报全部交齐）；app 渲染/闪烁启停/撤销重做同步全走状态机 | 新增2测试全过（空与全请假不误报、庆祝与警示模式及静态红），全量过；警示屏GUI未真机验证 |
| 第45轮 | TTS文案分段：tts.split_tts_segments 按句读→顿号逗号→硬切分段合成（首段先出声、单段失败不拖垮、缓存粒度细）；worker逐段合成播放 | 新增2测试全过（长名单分段、短文案与空文案），全量过；实际出声未真机验证 |
| 第46轮 | 数字中文读法：core.number_to_chinese（0-9999）+tts.spoken_number_text只转N人/N组/第N/共N等播报语境（12人→十二人，年份学号不动），云端与SAPI降级都念转换后文本、状态栏显示不动 | 新增2测试全过（读法表、语境转换与年份保护），全量过；实际读音未真机验证 |
| 第47轮 | TTS缓存清理：tts.prune_tts_cache 过期30天/残片<512B先清、再按最久未用删到100文件/50MB上限、保护刚合成文件、只删tts_*.mp3；worker合成后自动清理、残片缓存删掉重合成不复用 | 新增2测试全过（过期残片数量上限、大小上限与保护），全量过；真实缓存目录长期表现未真机验证 |
| 第48轮 | edge-tts失败分类重试：tts.classify_tts_error/tts_retry_plan（没装依赖不重试直降SAPI、网络/超时/空结果重试1次、未知直降级）+合成15秒超时+TTSPlayer依赖可注入mock测试 | 新增3测试全过（分类决策、mock瞬时故障重试成功、缺依赖直走SAPI），全量过；真实联网合成与SAPI出声未真机验证 |
| 第49轮 | 播报队列最新优先：tts.SpeechQueue状态机（空闲立即播/播报中排队最新覆盖旧待播/同文案拒绝防重复念/stop清待播），app状态栏提示已排队（此前播报中按F6直接拒绝像没按上） | 新增2测试全过（队列状态机、mock慢合成排队自动接播），全量过；实际播报时序未真机验证 |
| 第50轮 | TTS入口规范化：tts.sanitize_tts_text去控制字符/未替换占位符兜底删除/超长句读截断、normalize_tts_request音色非法回默认、edge_rate_str/sapi_rate_value语速统一映射（±50%↔SAPI±10）；worker与SAPI全走规范化请求 | 新增2测试全过（清洗占位符截断、语速映射与音色兜底），全量138测试过；实际播报未真机验证 |
| 第51轮 | 导出文件名安全清洗+重名编号：core.sanitize_filename_part（非法/控制字符、连续下划线、首尾点空格、超长截断、Windows保留名CON/COM1等）+unique_export_path/suggested_export_filename（重名自动(2)(3)编号防覆盖），app导出/图片对话框建议名接线 | 新增2测试全过（清洗与保留名、临时目录真实占名编号到(3)），全量过；保存对话框GUI未真机验证 |
| 第52轮 | CSV/Excel公式注入防护：core.spreadsheet_safe_cell（= + - @ | %开头含前导空白时前置单引号按文本显示，OWASP做法），rows_to_csv_text与write_xlsx统一走它（此前姓名/作业填「=2+2」会被Excel当公式） | 新增2测试全过（规则表、临时目录真实CSV解析与xlsx单元格data_type非公式），全量142测试过；Excel/WPS实际打开未真机验证 |
| 第53轮 | xlsx样式增强：抽core.write_rows_xlsx通用写出（表头深底白字/冻结表头/自动筛选/按内容列宽xlsx_column_widths汉字记2夹取10-36/打印标题行+横向适宽/未交红迟交黄请假灰配色/标签色），write_xlsx改走它 | 新增2测试全过（列宽逻辑、临时目录真实xlsx读回校验冻结/筛选/打印/填充色），全量144测试过；Excel打印预览未真机验证 |
| 第54轮 | 历史多场次批量导出：core.history_export_rows（全场次合并一张表按日期排序、只导未交/按科目过滤、无明细旧记录用pending_names兜底、坏记录跳过）+write_history_csv/xlsx+带日期范围文件名，app历史窗口加导出按钮 | 新增2测试全过（三场合并11行排序与兜底、临时目录真实CSV/xlsx行数核对），全量146测试过；历史窗口GUI未真机验证 |
| 第55轮 | 按组导出：core.group_export_plan/write_group_exports（每组一个文件、文件名带组别、重名编号不覆盖、只导未交时交齐组不生成空文件、xlsx先验依赖防半成品），app加「按组导出」选文件夹接线 | 新增2测试全过（临时目录真实生成2组文件逐行校验组别、二次导出编号、交齐组跳过），全量148测试过；选文件夹GUI未真机验证 |
| 第56轮 | 剪贴板文案三版式：pending_clipboard_text加style参数（group按组版默认旧行为不变/compact简洁版一行名单+催交句适合群公告/numbered编号版逐人带组别），app加「复制简洁版」按钮 | 新增1测试全过（三版式内容、未知版式回退、交齐一致），全量149测试过；剪贴板实际粘贴未真机验证 |
| 第57轮 | 导出完整性校验：core.verify_export_rows（行数/各状态人数/学号集合/场次字段与统计对账）+verify_csv_export（读回文件查BOM/表头/内容，公式防护引号还原比对，读不了不抛异常），app导出CSV后自动对账并在结果里报告 | 新增2测试全过（正常对账、删行篡改与无BOM文件被检出、缺文件容错），全量151测试过；GUI提示未真机验证 |
| 第58轮 | 导出目录记忆回退：core.resolve_export_dir（展开~/环境变量，依次试记忆目录→其父目录（存成文件路径时）→桌面→主目录→当前目录，报告来源与是否变化），app四处导出对话框统一接线（此前记忆目录被删/U盘拔掉时对话框初始目录失效） | 新增1测试全过（临时目录真实验证五级回退链），全量152测试过；对话框GUI未真机验证 |
| 第59轮 | 导出后打开文件夹：core.open_folder_command纯逻辑构造（Windows explorer /select,路径 选中文件、含空格逗号整体一参数、目录/已删文件打开目录、mac/Linux兜底），app导出成功后询问打开并Popen执行、失败提示路径 | 新增1测试全过（三平台命令构造与特殊路径），全量153测试过；Windows资源管理器实际弹出未真机验证 |
| 第60轮 | 周报汇总导出：core.weekly_report_data（近7天每场完成率+整体加权完成率+未交排行，坏日期跳过、无stats旧记录按明细重算）+weekly_report_csv_text/write_weekly_report_csv（场次汇总段+排行段一张表）+weekly_report_text剪贴板版，app历史窗口加导出周报/复制周报 | 新增2测试全过（周报数学50%与窗口过滤、临时目录真实周报CSV内容与剪贴板文案），全量155测试过；历史窗口GUI未真机验证 |
| 第61轮 | 保存序列化紧凑化：save_state/snapshot_profile 改 separators 紧凑 JSON（indent=2 让 json 退回纯 Python 编码器，是每次点名保存卡顿主因），存档机器读不需要缩进 | 云端 Linux 实测典型档(50人+200场历史)保存 111.1→20.2ms/次、文件 3308→1641KB；新增2测试（往返+体积、宽松性能阈值）全过 |
| 第62轮 | 保存合并写入：core.SaveCoalescer（停手0.8s写一次、连续操作最长拖3s必落盘、generation防旧定时器），app 普通勾选/打字改科目走合并，退出/新建场次/导入/切换班级/设置走立即保存，恢复备份前取消待写防覆盖 | 新增3测试全过（50连点合并为1次写、max_delay封顶、cancel）；按第61轮实测20.2ms/次推算50连点写盘约1010→20ms（推算口径）；GUI定时器未真机验证 |
| 第63轮 | 启动读档合并：core.load_all_state 一次读+解析+自愈拿名单/历史/多班级（此前 load_state+load_history+load_profiles 同文件解析三遍），load_state 改走它保持接口，app 启动与恢复备份后改用它 | 云端实测典型档三连读 64.2→load_all 28.0ms；新增2测试（与旧三连读等价、缺失/损坏）全过 |
| 第64轮 | 启动自检免重读：startup_self_check 加 known_state_ok，app 传 load_all_state 的 file_ok，不再把整个 data.json 再读一遍解析（目录可写/磁盘检查保留） | 云端实测自检 10.6→0.12ms；新增1测试（传 known 时不重读、不传行为不变）全过 |
| 第65轮 | 名单增量渲染：core.roster_view_plan/roster_row_key diff 计划（集合/顺序不变只重绘变化行，变了才全量重建），app refresh_list 复用已有按钮只 configure 变化行（此前每次点名销毁+重建全部按钮，500人=1000控件） | 新增2测试全过（500人点1人只update1行、过滤/排序触发rebuild）；云端实测 diff 计划本身 500人 0.22ms（GUI控件重建耗时无法云端测，未真机验证） |
| 第66轮 | 搜索防抖：抽 core.Debouncer 通用防抖（SaveCoalescer 改继承它），app 搜索框输入停手150ms才 filter+sort+重绘（连续输入最长拖600ms），此前每个按键全量刷一遍 | 新增1测试全过（连打10字只刷1次、保存合并参数不回退）；云端实测500人 filter+sort 0.36ms/按键（不含GUI重绘，未真机验证） |
| 第67轮 | 统计单遍聚合：core.dashboard_stats 一次遍历产出总统计+未交名单+按组进度+状态标签，group_progress 改字典单遍（此前每组扫全名单 O(人数×组数)），app refresh_stats 改用它 | 新增2测试全过（与旧四函数组合逐项等价）；云端实测500人70组统计组合 2.51→0.33ms、group_progress 2.21→0.28ms |
| 第68轮 | 正则预编译+键缓存：clean_name 干净姓名快速路径+三正则预编译、normalize_student_id 预编译、全角数字表常量、_natural_key 预编译 split+lru_cache、list_groups 集合判重 O(n) | 新增2测试全过（清洗等价表含旧行为、排序/分组不变）；云端实测500人按组排序 2.83→0.51ms、按学号 0.99→0.08ms、clean_name×500 2.51→0.66ms、list_groups 0.30→0.03ms、导入解析500人 21.8→18.9ms |
| 第69轮 | 历史查询单遍：weekly_report_data 排行同遍累加（抽 _accumulate_pending/_ranking_from_agg 与 pending_counts 共用，此前周报算完再调 pending_counts 重扫200场）、write_weekly_report_csv 只算一遍数据、history_export_rows 先按科目过滤再排序 | 新增2测试全过（周报排行与 pending_counts 逐项等价、科目过滤行数）；云端实测200场周报数据 2.13→1.41ms、周报落盘 4.10→1.77ms |
| 第70轮 | 大表导出：xlsx 列宽单遍+封顶跳过+_display_width 缓存（历史10k行日期/科目/姓名大量重复）、CSV 生成器流式写出免中间大列表、spreadsheet_safe_cell 首字快速路径、xlsx 状态填充对象复用 | 新增3测试全过（列宽与旧算法逐列等价、CSV/公式防护不变、xlsx真实写出500行）；云端实测列宽10k行 60.9→14.2ms，CSV文本新旧约持平(18.3ms量级)但内存更省，xlsx总耗时由openpyxl主导波动大不报增益 |
| 第71轮 | WCAG对比度校验：core.parse_hex_color/relative_luminance/contrast_ratio/best_text_color/audit_color_pairs，状态/主按钮/倒计时配色收进core（状态字改深色、倒计时warning加深、警示红加深），ui_color_pairs清单18组；app名单/主按钮/倒计时改走core配色 | 新增3测试全过（黑白21:1已知值/18组配色全过下限、正文级≥4.5/最佳文字色），实测状态配色8.2-11.0:1；投影实际观感未真机验证 |
| 第72轮 | 名单字号/列数自适应：core.roster_layout 按名单区宽度算列数2-7/字号10-14（人少放大、人多缩小、列宽总和不超可用宽），app画布Configure监听签名变化才重排+列权重拉伸（此前固定4列11号，最小窗口第4列被裁） | 新增3测试全过（560px不裁列/字号档位与人数修正/坏输入兜底），实测560→2列10号、760→3列11号、1600→6列14号；Tk真实像素与拉伸重排未真机验证 |
| 第73轮 | 窗口位置记忆与越界修正：Settings加window_geometry（存档清洗），core.parse/format/normalize/clamp_window_geometry（标题栏可达判定、负坐标副屏保留、完全屏外移回主屏居中、尺寸夹取、小屏不超屏），app启动恢复位置、保存时顺带记位置（最大化不记） | 新增3测试全过（解析/屏外救回与双屏保留/尺寸夹取与设置往返）；多屏与投影切换真实表现未真机验证 |
| 第74轮 | 高对比主题：core.THEMES普通/高对比两套配色+normalize_theme/theme_palette深拷贝/theme_color_pairs审计，Settings加theme持久化，app设置下拉切换即时刷新主按钮/名单/统计/未交区/倒计时 | 新增3测试全过（高对比13组配色全≥7:1 AAA、普通≥4.5/主题名清洗与副本隔离/设置往返旧档兼容），实测高对比最低7.88:1；主题切换GUI未真机验证 |
| 第75轮 | 状态栏消息队列：core.StatusMessageQueue优先级+TTL（重要30秒不被普通提示刷掉、普通排队且寿命从排队结束起算、同文案续命不堆叠、过期自动清除），app全部状态栏直写改走_set_status队列入口（保存异常/自检/降级/TTS失败标重要）+每秒过期刷新 | 新增3测试全过（重要不被刷/同级最新与去重/新警告替换与TTL夹取，假时钟）；状态栏实际显示时序未真机验证 |
| 第76轮 | 按钮可用状态：core.action_availability按名单状态算20个动作启停+禁用原因（交齐/全请假禁用催交类、空名单禁用大部、历史恒可用），StatusHistory加can_undo/can_redo，app按钮统一登记引用随统计刷新启停（顺带修主按钮引用被pack()返回值覆盖为None） | 新增4测试全过（收取中全开/交齐只禁催交类/空名单与全请假/撤销重做标记）；按钮灰显实际观感未真机验证 |
| 第77轮 | 触控目标尺寸：core.touch_target_layout按字号/缩放算姓名钮ipady与删除钮字符宽/ipadx，保证估算高宽≥48px（删除钮此前约30px挨着姓名钮易误删），app名单按钮与警示退出按钮接线加大 | 新增3测试全过（字号10-14×缩放1/1.25/1.5全≥48px、字小补边多、坏输入夹取；首版取整少0.8px被测试抓出已修）；白板手指实际点按未真机验证 |
| 第78轮 | 进度条分档配色：core.progress_appearance完成率<50红/50-79橙/80-99蓝/100绿/空名单灰+阶段文案（NaN夹取、空名单不误报100%），app改自绘Canvas进度条（ttk在Windows主题下不听改色）+百分比字色按对比度自动选 | 新增3测试全过（分档边界/空与夹取/高对比变体可读）；自绘进度条实际渲染未真机验证 |
| 第79轮 | 空状态引导：core.empty_state六种空状态（标题+说明+下一步动作）+roster_empty_kind区分真空名单/搜不到/只看未交已交齐，app名单区/未交区/历史窗口接线（顺带修统计区一行重复显示） | 新增2测试全过（六种文案齐全含动作指引、空因判定矩阵）；空状态实际显示未真机验证 |
| 第80轮 | 快捷键单源+帮助：core.SHORTCUTS表统一映射/帮助/README（shortcut_action改查表、help_text自动生成防文档漂移），新增F1帮助，app帮助按钮+窗口接线 | 新增3测试全过（表内每条可映射且无重复组合、旧映射回归含Ctrl+C不拦截、帮助文案含全部快捷键）；帮助窗口GUI未真机验证 |
| 第81轮 | 版本号单源：core.__version__/APP_NAME/app_title() 一处定义，app 窗口标题改引用（此前 app 写死 VERSION="1.0.0"、README 另写一份，改版易漂移） | 新增1测试全过（版本格式/标题拼接/app 无写死字面量/README 标题与单源一致） |
| 第82轮 | --self-test 无界面自检：core.run_self_test 临时目录跑8项核心冒烟（名单/统计/文案/闪烁上限/解析/快捷键/对比度/存档往返+CSV BOM），app 入口支持 --self-test/--version 退出码0/1，windowed exe 无控制台时报告写 selftest-result.txt | 新增2测试全过（自检全PASS、子进程实跑两命令退出码0+报告文件生成）；云端实跑 --self-test 8/8 通过；exe 本身未真机验证 |
| 第83轮 | 类型标注补全：core/tts/app 全部90个缺标注函数补返回值标注（app方法->None、_add_button->ttk.Button、_on_key->Optional[str]、switch_class五元组、parse_window_geometry->Optional[dict]等按真实返回值标） | 新增2测试全过（AST扫描三文件零缺标注、核心函数get_type_hints可解析），全量过 |
| 第84轮 | 异常处理收窄：core 9处 except Exception 收窄为具体类型（字体OSError/JSON解析ValueError/读档OSError+ValueError+TypeError+KeyError+AttributeError等），core宽捕获10→2；保留的7处全项目宽捕获（损坏容错/edge-tts第三方/界面回调/自检）同行注明理由，无裸except | 新增2测试全过（AST外源码扫描无裸except且宽捕获≤7均有理由、坏数据路径收窄后仍容错），全量过 |
| 第85轮 | 重复代码抽取：完成率公式四处内联（compute_stats/dashboard_stats/按组进度/周报）抽 core.completion_rate(done,due) 单源，口径（迟交算完成、due=0按1.0）只维护一处 | 新增2测试全过（函数语义、四调用方与旧公式逐项等价、源码无内联残留），全量过 |
| 第86轮 | 魔法字符串常量集中：core 新增 BACKUP_DIRNAME/LOG_FILENAME/TTS_CACHE_DIRNAME/LOCK_SUFFIX/SELFTEST_REPORT_FILENAME，app/tts 改引用（此前备份/日志/缓存目录名三文件写死） | 新增2测试全过（常量值、三文件无散落字面量、路径构造走常量），全量过 |
| 第87轮 | 长函数拆分：core 最长函数 parse_roster_text 98→60行，拆出 _roster_rows（分隔符/csv解析）/_roster_row_fields（列推断，顺带消除 _infer_row 双调用）/_cap_roster_result（超大名单截断与提示封顶） | 新增2测试全过（四种名单格式+重复学号/空文件/纯表头等价、子函数直测），全量过 |
| 第88轮 | build_windows.bat 健壮性：先查项目文件齐全、Python 探测（python 不行回退 py -3）+版本≥3.10校验、版本号从 core 单源读取、pip 两步失败即停（此前 pip 升级失败不查）、打包前源码 --self-test、打包后校验 exe 存在+大小并运行 exe --self-test 查退出码；文件改 CRLF 行尾 | 新增1测试全过（脚本内容断言+CRLF校验），全量过；bat 本身未在 Windows 真机运行验证 |
| 第89轮 | PyInstaller spec 完善：hiddenimports 补 PIL 三模块（未交图片此前漏声明、exe 里会缺）、sample_roster.csv 作数据文件随包、icon.ico 存在才用不报错、exe 版本资源由 core.windows_version_info_text 按版本号单源生成（生成失败不阻断打包）、排除 tkinter.test | 新增2测试全过（版本资源文本含单源版本且语法合法、spec 内容与语法校验），全量过；spec 未在 Windows 真机打包验证 |
| 第90轮 | requirements 分组+发布文件：requirements.txt 补漏列的 Pillow（README 提了但文件没列、打包机装不全）并分可选运行时/仅打包机两组、每条带版本下限，新增 requirements-build.txt（PyInstaller）、.gitignore（data.json/backups/缓存/产物防真实名单入库）、RELEASE-CHECKLIST.md（Windows 真机逐项清单） | 新增2测试全过（依赖齐全带下限、gitignore 与清单关键项），全量过 |
| 第91轮 | 修误植初始化行真bug：save/_flush_save/restore_backup_dialog 三处混入 __init__ 初始化行，每次保存清空名单控件缓存（第65轮增量渲染失效、全量重建）并重置搜索防抖器且不取消已排搜索定时器（孤儿定时器/generation撞号），三处共12行删除 | 新增2测试全过（AST扫描：_roster_widgets 只在 __init__/refresh_list 重置、_search_debouncer 只在 __init__ 创建），py_compile通过；GUI实际重绘未真机验证 |
| 第92轮 | 端到端全链路回归：导入sample_roster→新建场次→整组勾选+迟交/请假→dashboard与compute_stats一致→一键计划/催交文案→导出CSV对账→带历史存档→重启恢复→下一场递增重置；run_self_test 新增第9项「端到端收作业链路」冒烟，打包后自检也查整链 | 新增2测试全过（全链路、自检含端到端项且全PASS）；GUI操作链未真机验证 |
| 第93轮 | 50人一轮收作业流程模拟计时：逐个点名50次（每次统计刷新+名单diff计划）+搜索排序5次+导出CSV+存档（50场历史）全链逻辑计时，阈值2秒防数量级退化 | 新增1测试全过；云端Linux实测三段约5.2ms/0.6ms/4.6ms（逻辑层口径，GUI重绘耗时未真机验证） |
| 第94轮 | 旧版本存档兼容回归：构造最早版 data.json（无version/history/profiles/current_class、settings无theme/窗口位置、状态无迟交）加载须无警告、缺省补齐（主题normal/默认班级）、保存升级version=2新格式且姓名状态语速不丢 | 新增1测试全过；真实旧档文件未留存，格式按初版字段重构 |
| 第95轮 | 快捷键四方一致性回归：SHORTCUTS单源表↔shortcut_action映射↔app._on_key处理器（AST核对动作集合相等）↔help_text↔README表格；发现并修复README漏写Ctrl+Shift+Z | 新增1测试全过（每条快捷键可映射、有处理器、帮助与README均有记载，普通Ctrl+C不拦截）；实际按键手感未真机验证 |
| 第96轮 | 导出对账矩阵回归：四状态混合名单（含「=2+2」公式开头姓名/作业）×全量/只导未交，CSV独立读回逐行核学号/状态/日期且各状态人数与dashboard统计一致、公式防护引号在位，xlsx读回同核 | 新增1测试全过（CSV+xlsx双格式对账，云端有openpyxl实跑）；Excel/WPS实际打开未真机验证 |
| 第97轮 | 警示+播报联动全状态矩阵：空名单/全员请假/全交齐/只有迟交/有未交 × 闪烁开/关共10组合，核start_collection_plan/alert_view_state/action_availability三处决策一致（开警示⇔有未交⇔alert模式⇔催交按钮可用，闪烁只在有未交且开启时） | 新增1测试全过（10组合全一致）；全屏与播报实际效果未真机验证 |
| 第98轮 | 备份恢复+多班级隔离全链路：A班勾选→新建B班改动→切回A不串扰→存档→强制备份→再改存档（节流不覆盖好备份）→主档写坏→load_all自动从备份恢复（恢复备份版而非损坏前版）且双班profiles/current_class完好、恢复后切B班改动仍在 | 新增1测试全过；设置里手动恢复按钮GUI未真机验证 |
| 第99轮 | README逐项核对修正+升版发布：修过时描述（文件损坏改为优先备份恢复真实名单）、文件清单测试范围更新至r91_100并加CHANGELOG行、补第91-100轮功能条目；core.__version__升1.1.0（README标题同步）；新增CHANGELOG.md汇总100轮十批要点并明示未真机验证项 | 新增1测试全过（版本/README/CHANGELOG三方一致） |
| 第100轮 | 优化日志完整性自检+发布终验：新增测试锁死OPTIMIZE-LOG恰好100行、编号1-100各一次顺序递增、每行改进点与验证结果非空；批末全量py_compile+unittest+--self-test实跑并清理运行产物（__pycache__/临时存档） | 新增1测试全过；终验结果见交付汇报（全量测试数/self-test项数以实跑为准） |
