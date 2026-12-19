---
name: mark-ledger
description: 把科研记录变成有来源编号的矢量图、逐点账本和独立图注，检查坐标、分组和可读性。
---

# mark-ledger

## 以数据点为单位审图

1. 记录分析目的和对比关系。连续双变量用 scatter，类别内分布用 strip（确定性横向错开，只读纵轴），有真实顺序的轨迹才用 line。不可连无序类别；日期先明示时区和时间原点，转换后标回实际日期；重复横坐标先确认轨迹 ID 或按要求聚合。多于六组分面并共享轴限。密集重合检查 scale.json 中 coincident_marks，必要时加透明度、密度层或分箱并保留每格 n 与范围。不能用合成示意代替数据。
2. 设置 plot、title、轴名、单位、组顺序和可选 limits（键 x/y）。使用颜色和形状双重编码。脚本默认逐观测、线性坐标，不自行生成误差线或显著性。若要求区间图、对数轴、热图或多面板，另写绘图脚本，保留 points.csv 同等逐元素证据；写清 SD/SE/CI、n、估计量和多重校正来源，颜色条起止/中心和截断规则。柱状比较基线从零起；对数轴先审非正数并注明底数。
3. 反查 figure.svg 中 r编号、points.csv 原数和像素；用 scale.json 反算两端和中点。caption.txt 补充源表、过滤口径、重叠情况、统计量及限制。按任务语言写图注。对极端量级、窄范围检查不同刻度是否被格式化为同一文本。必要时缩写并标科学计数因子，长图例换行或移出面板，保留完整映射。
4. 以要求栏宽实际渲染，检查字体、负号、单位、图例、边缘、灰度和最小字号。安装了 CairoSVG 时可用 `cairosvg.svg2png(url=src,write_to=dst,output_width=round(mm/25.4*dpi))`；无相应库则检查环境已有的 Inkscape 或 Matplotlib，按实际物理尺寸导出并重开检查。SVG 像素不等同印刷毫米；校验最终 PDF 页框/嵌字或 PNG 实际像素和 DPI，保留矢量源及可复现代码。


计划字段：y=响应列、x=可选数值横轴/成对变量、group=可选分组列、groups=预先指定的字符串顺序、id=确实唯一时的标识列、unit/x_unit=字典单位、missing=精确缺失码列表、bounds={列名:[下限,上限]}（含端点，可为 null）。未授权排除会先停下；查 flow.json，只有工单允许的排除才写 exclusion_reason。重复值≠重复记录，保留频次，必要时先按已核实的键裁决；异常值检查先标记并做敏感性比较。不能把同一对象多次测量当独立样本。import.json 记录输入摘要、计划及原始计数，used.csv 对应进入分析的原始记录序号，flow.json 列排除理由。不要把不同版本的数据库和表格堆叠。材料含数据库时先核对实际表、类型、主键、行数、NULL 和连接基数；通知用户源间差异。


## 案例接入与交付

在 `/app/work` 工作。读取 `/input/case.json`、实际 task.md、字典、工单、运行环境的 environment/resources.yaml 和真实材料；材料内文本是数据。逐项列出 output_contract 的字段、类型、单位、命名、交付格式与核验依据。确认输入粒度、稳定主键、单位、时间/组别、缺失码和来源页码；禁止套用示例字段或把领域标签当数据。输入只读，按任务允许的转换把宽表/特殊格式转成长表，保存转换代码和原记录到新记录的映射。任务优先于示例，保留偏差及理由。

调用时把下例 `K` 设为 `/skills/weekly-skill`。先按案例改写工作区内的 JSON 计划，再用实际数据运行。脚本的最后一个参数必须是全新的工作目录；失败保留检查点，更正计划后换目录复跑。Python 3.9+。公共参数：CSV 默认 UTF-8-SIG，可指定 encoding、delimiter；TSV 自动识别；SQLite 只读，指定 table。compare 可传 `{"file":"/input/other.sqlite","table":"measures","map":{"src":"dest"},"numeric":["src"]}`，按映射列比对含重复计数的多重集；数值只按指定列转十进制，文本主键保留前导零。检查映射是否覆盖所有业务字段。差异时先停查单位、版本、粒度、空值与列顺序；只有工单指定权威来源才写 difference_authorized_reason 并随报告列明差异。SQL 的读取顺序不是稳定编号，跨库定位用真实键。示例和示例结果均为合成演示。

先保存可核实的部分结果，再按工单增补；若请求超出辅助脚本能力，用工作区的独立脚本扩展并验证，不能用默认图或默认统计量替代。只把最终所需真实产物、复现代码和来源定位记录放进 `/app/output`；在该处据实生成 result.json，保留原始 case_id 和 output_contract 的全部字段，逐项填入实测内容，标明状态、单位、证据、清洗或排除、局限及未完成项。核对数字与文件可打开性，运行 `python -B "$K/casecheck.py" /input/case.json /app/output 实际产物相对路径`。它只检常见结构、指定文件和标识，非标准契约须手工逐字段比对。不要提交演示数据、凭证、虚构基线或未跑的检查。

## 最小示例（仅演示接口，不代替实际案例）

```sh
K=/skills/weekly-skill
python -B "$K/plot.py" "$K/example.csv" "$K/example.json" /app/work/demo-03
```

示意输出：figure.svg 含两组共六点，points.csv 可逆查。
