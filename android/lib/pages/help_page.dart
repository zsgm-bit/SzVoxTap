import 'package:material_ui/material_ui.dart';

import '../services/screen_mode.dart';

/// 帮助页：设置页里原来那些解释性长文案全部搬到这里。
///
/// 设置页只保留可操作的控件，说明按主题折叠在这里——想查的人点开看，
/// 不想看的人不会被大段文字干扰。
class HelpPage extends StatefulWidget {
  const HelpPage({super.key});

  @override
  State<HelpPage> createState() => _HelpPageState();
}

class _HelpPageState extends State<HelpPage> {
  @override
  void initState() {
    super.initState();
    // 二级页面期间锁定竖屏并恢复系统栏
    ScreenMode.pushOverlay();
  }

  @override
  void dispose() {
    ScreenMode.popOverlay();
    super.dispose();
  }

  static const _sections = <_Section>[
    _Section(
      title: '连接',
      icon: Icons.link_rounded,
      items: [
        _Item(
          q: 'USB、Wi-Fi、蓝牙三种连法有什么区别？',
          a: 'USB 与 Wi-Fi 都走 TCP：手机主动连电脑的 5005 端口，USB 靠 adb reverse '
              '把 127.0.0.1:5005 映射到手机，Wi-Fi 走同一局域网。这两种通道是双向的，'
              '所以能做光标位置回传、一键回中、场景边判定。\n\n'
              '蓝牙 HID 是单向的（手机当鼠标键盘，电脑没法回话），免驱、不依赖网络，'
              '但拿不到光标坐标，也不能传语音。',
        ),
        _Item(
          q: '连接码和配对 PIN 分别用在哪？',
          a: '电脑端只给一条通用连接码，里面同时带局域网与 USB 两个地址；扫码或粘贴后 App 自动选通道。\n\n'
              'PIN 只在浏览器扫码打开配对页时需要输入；App 内扫码不需要。',
        ),
        _Item(
          q: 'HID 注册被拒绝怎么办？',
          a: '先在系统蓝牙里与电脑配对一次（电脑设备列表里出现「输入设备」即成功），'
              '再回到设置页点「注册 HID」。\n\n'
              '如果当前是 USB / Wi-Fi 直连，输入根本不走蓝牙，'
              '「注册 HID」只是可选项，被拒绝也不影响触控板和快捷键使用。',
        ),
        _Item(
          q: '断线后会自动重连吗？',
          a: '会。App 回到前台（含息屏唤醒）时如果链路已断，会尝试用上次成功的连接码重连。\n\n'
              '电脑端每次启动都会换新的 token，所以电脑重启后旧连接码会失效，需要重新扫一次。',
        ),
      ],
    ),
    _Section(
      title: '触控板与快捷键',
      icon: Icons.touch_app_rounded,
      items: [
        _Item(
          q: '触控板上的手势分别对应什么？',
          a: '单指轻点 = 左键；单指移动 = 光标（任何速度/停顿都只移动光标，不会误触发选中）；'
              '选中/拖拽用「双击后按住拖动」或开启三指拖移，也可用下方三键条按住左键；'
              '单指静止按住 ≥1 秒 = 长按动作（默认 1200ms，默认查词，可改成右键 / 中键 / 关闭）；'
              '一旦移动或进入拖拽选中状态就自动取消，不会和选中操作抢手势。\n\n'
              '双指上/下滑 = 页面上下滚动，左/右滑 = 页面左右滚动；双指捏合/张开 = 缩放（Ctrl/⌘ + = / -）；'
              '双指旋转 = 旋转（Ctrl/⌘ + , / .）；双指轻点默认右键（对齐妙控板）。\n\n'
              '三指上/下滑 = 音量加 / 减；三指轻点默认中键（可配置为查词 / 关闭）；'
              '在设置中开启「三指拖移」后三指移动改为拖移。\n\n'
              '四指下滑 = 显示桌面，四指左/右滑 = 切换桌面，四指上滑默认关闭；'
              '五指轻点 = 语音开关，五指双击 = 语音常开，五指捏合 = 启动台，五指张开 = 显示桌面。'
              '四指各方向与五指各动作均可在 设置 → 多指手势自定义 中修改。',
        ),
        _Item(
          q: 'MAC 全屏触控板是什么？',
          a: '默认是 WIN 竖屏布局；在设置或触控板右上角切换到 MAC 后，App 会进入整屏触控板：'
              '只允许左右横屏，并随重力传感器在左右横屏方向间切换；'
              '隐藏顶栏、方向键区、输入栏、底栏和鼠标三键条，整屏都是触控板。\n\n'
              '固定按键布局：左列 主页（打开资源管理器）/ 桌面（显示桌面）/ Fn / 空格，'
              '右列 Esc / Backspace / 多功能键 / Tab。\n\n'
              'Fn：弹出 Fn 自定义键选择框（可多个，如 F4，可在 设置 → MAC 全屏触控板 中勾选），'
              '同时右侧多功能键面板以 Fn 层弹出（音量 ± / 上一首 / 下一首）。\n\n'
              '多功能键：弹出方向面板，显示 上 / 下 / 左 / 右 / OK。\n\n'
              'MAC 模式下使用更细腻的手势阈值：双指捏合/张开、旋转更容易触发，'
              '开启三指拖移时确认更快，四指滑动所需距离更短，接近妙控板的线性跟手；'
              '五指动作保持不变，继续支持自定义。\n\n'
              '双指滚动与指针移动在手机端按 8ms 节拍合并发送：电脑端 macOS 走像素级滚动，'
              'Windows 按 40px = 1 档折算滚轮并累积余量，滚动手感更顺滑。\n\n'
              '右上角有一个小型「切换 WIN」胶囊：点一下回到竖屏布局；'
              '胶囊的显示开关与透明度也在设置里调整。MAC 模式右上角不再放设置入口。'
              'WIN 模式以及其他页面会恢复竖屏锁定。',
        ),
        _Item(
          q: '触控板右上角的 MAC / WIN 是什么？',
          a: 'WIN 模式（默认）按 Windows 快捷键发送（Ctrl 缩放/旋转、Win+Tab 任务视图、Win 切桌面等），保持竖屏布局；'
              'MAC 模式按 macOS 快捷键发送语义手势（⌘ 缩放/旋转、调度中心、启动台等），'
              '并启用全屏横屏触控板。\n\n'
              '触控区域移动时不再显示蓝色高亮；移动轨迹可在 设置 → 手势与指针 → 显示轨迹 中开关。\n\n'
              '通过 TCP 连接时，手势以语义发给电脑端，电脑端始终按自己实际系统翻译；'
              'MAC/WIN 模式主要影响蓝牙 HID 回退时发出的快捷键，同时会同步给电脑端记录。',
        ),
        _Item(
          q: '双指点击为什么没有反应 / 变成截屏？',
          a: 'MIUI 的「双指识屏」「三指截屏」会在系统层抢先吃掉触摸事件，'
              'App 内改判定也抢不回来。可在系统设置 → 更多设置 → 快捷手势里关闭「三指截屏」，'
              '设置 → 特色功能里关闭「传送门/识屏」；也可以在 App 设置里把「双指轻点」关闭，'
              '或改用触控板下方三键条。',
        ),
        _Item(
          q: '手感和防误触可以调吗？',
          a: '设置 → 手势与指针里可以调：触控板 DPI（100~1000，步进 50；WIN / MAC 各自独立，默认 WIN 500 / MAC 400）、'
              '长按时间（800~2000ms，默认 1200ms）与长按动作（默认查词）、'
              '滚动速度（0.4x~2.5x）、多指手势总开关、'
              '三指拖移、捏合缩放、双指旋转、触感反馈及强度（轻/中/强）、'
              '手掌大面积触点过滤、画布边缘防误触。\n\n'
              '「压感重按」是实验功能（默认关闭）：仅部分设备会持续上报中间压感值时生效，'
              '不支持压感的设备请使用长按触发查词。',
        ),
        _Item(
          q: '需要中键/右键时按哪里？',
          a: '用触控板下方那条三键条。它不经过系统手势识别，压住左键滑动就是拖拽。',
        ),
        _Item(
          q: '想让双指/三指轻点生效怎么做？',
          a: '系统设置 → 更多设置 → 快捷手势，关掉「三指截屏」；'
              '设置 → 特色功能 → 关闭「传送门/识屏」。关掉之后在设置页打开对应开关即可。',
        ),
        _Item(
          q: '两侧 8 个快捷键怎么定？',
          a: 'WIN 模式主界面：左排 Home · Cus1 · Fn · Space，右排 Esc/Del · Cus2 · P/P · Tab；'
              'MAC 全屏触控板：左列 主页 / 桌面 / Fn / 空格，右列 Esc / Backspace / 多功能键 / Tab（Fn 自定义键在设置里勾选）。\n\n'
              'Cus1 / Cus2 / Cus3 是自定义位，单击、双击、长按的动作在电脑端「按键映射」里设置，'
              '改完 App 连接后自动拉取。',
        ),
        _Item(
          q: '主界面语音按钮和五指语音怎么用？',
          a: '主界面语音按钮：点按 = 语音常开（再点一下结束），长按 = 语音条输入'
              '（松开立即结束并发送）。\n\n'
              '五指轻点 = 语音开关：点一下开始说话，再点一下结束并上屏；'
              '五指双击 = 语音常开：电脑端持续接收音频并按静音自动分句，边说边识别，'
              '每说完一句就立即注入到光标处；再双击一次结束，常开中轻点语音按钮也会结束。\n\n'
              '识别语言默认「中英混合」，可在电脑端「语音 → 识别语言」切换中文 / 英文 / 中英混合；'
              '两种语音动作以及五指捏合/张开都可以在 设置 → 多指手势自定义 里改绑其他动作。',
        ),
        _Item(
          q: '方向键中间的 Fn 是做什么的？',
          a: '点亮后四个方向变成多媒体键：上/下是音量加减，左/右是上一首/下一首。'
              '再点一次回到方向键。',
        ),
      ],
    ),
    _Section(
      title: '语音输入',
      icon: Icons.mic_none_rounded,
      items: [
        _Item(
          q: '模式 4 是什么？',
          a: '手机只负责采集与 Opus 编码，识别、整理与注入全部在电脑端完成。'
              '电脑端没启动时不会有任何输出。',
        ),
        _Item(
          q: '「Opus 20ms」和「延迟 xx ms」分别是什么？',
          a: '20ms 是编码的帧长（Frame Size）：每 20ms 采一帧送出去，帧越长越省带宽但延迟越大。\n\n'
              '延迟是实测算出来的端到端时延 = 采集一帧（20ms）＋ 半程网络往返（ping/pong 实测）'
              '＋ 电脑端解码与注入（约 2ms）。USB 直连一般在 20ms 出头，Wi-Fi 会随信号波动。',
        ),
        _Item(
          q: '识别语言和出错了怎么办？',
          a: '识别语言默认「中英混合」，可在电脑端「语音 → 识别语言」切换中文 / 英文 / 中英混合，'
              'App 端不单独保存语言设置。\n\n'
              '电脑端「语音 → 编辑引擎…」里内置豆包 API 的服务地址、AppID、AppKey 都可以直接修改并保存，'
              '改坏可点「恢复默认」；识别记录默认关闭，需要在电脑端「语音 → 保存识别记录」手动打开才会保存。',
        ),
        _Item(
          q: 'PCM 兜底是什么意思？',
          a: '设备不支持 Opus 编码时会退回裸 PCM：延迟更低，但带宽占用高很多，'
              'Wi-Fi 差的时候容易断音。',
        ),
      ],
    ),
    _Section(
      title: '飞鼠',
      icon: Icons.air_rounded,
      items: [
        _Item(
          q: '飞鼠怎么操控？',
          a: '按住飞鼠操控区后晃动 / 倾斜手机移动光标，松手立即锁定；'
              '三键条的点按仍然有效。\n\n'
              'MAC 模式下飞鼠已禁用（任何入口都会自动回到触控板），避免误触干扰。',
        ),
        _Item(
          q: '光标为什么会自己飘？',
          a: '陀螺仪静止时仍有 0.005~0.02 rad/s 的零偏，而光标位置是角速度的累加，'
              '零偏会被一直积分成「漂移」。\n\n'
              '现在停手 0.3 秒就会自动把当前姿态认成零点并重估零偏，慢速漂移不会再累积。',
        ),
        _Item(
          q: '「重定位」和「一键回中」有什么不同？',
          a: '重定位：把手机当前朝向设成新零点，光标位置不变——等价于把有线鼠标'
              '抬起来放回垫子中央。不需要读光标坐标，蓝牙也能用。\n\n'
              '一键回中：让电脑把光标拉回屏幕中心，用于光标卡在边缘或找不到。'
              '需要 USB / Wi-Fi 通道；也可以长按顶栏「飞鼠」胶囊触发。',
        ),
        _Item(
          q: '触控板右上角那个小方块是什么？',
          a: '整个电脑桌面的缩略图 + 光标位置（多屏时是所有屏幕合并后的范围）。'
              '光标顶到屏幕边缘时边框会变黄并提示，反向转手腕即可脱离。\n\n'
              '纯蓝牙通道拿不到坐标，这时会退回一个方向箭头。',
        ),
        _Item(
          q: '飞鼠 DPI 和平滑怎么调？',
          a: '飞鼠 DPI（100~1000，步进 50；WIN / MAC 各自独立，默认 WIN 500 / MAC 450）：'
              '觉得转手腕太费劲就调大，觉得微操飘就调小。\n\n'
              '平滑 0.0~0.8（默认 0.55）：调大更顺但略滞后，调小更跟手但抖。',
        ),
      ],
    ),
    _Section(
      title: '故障排查',
      icon: Icons.build_rounded,
      items: [
        _Item(
          q: '飞鼠开了但光标不动？',
          a: '先看设置页「飞鼠 → 状态」：如果显示「等待陀螺仪数据」，说明传感器没出数据。'
              '部分机型对高采样率有限制，App 已降到 50Hz 规避。\n\n'
              '如果显示「运行中」但光标不动，检查输入通道是否已连电脑（顶栏 HID 胶囊颜色）。',
        ),
        _Item(
          q: '触控板慢速移动一顿一顿？',
          a: '这是亚像素余量被丢弃导致的，当前版本会把不足 1px 的增量累积到下次一起发。'
              '如果仍然明显，把「触控板 DPI」调大一点。',
        ),
        _Item(
          q: '点连接提示配对码校验失败？',
          a: '连接码里的 token 每次电脑端启动都会变。重新扫码或粘贴最新的连接码即可；'
              '旧的连接码会被自动遗忘，避免下次启动反复失败。',
        ),
      ],
    ),
  ];

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D0F13),
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D0F13),
        elevation: 0,
        title: const Text('帮助', style: TextStyle(fontSize: 17)),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 28),
        children: [
          for (final s in _sections) _SectionCard(section: s),
          const SizedBox(height: 8),
          const Text(
            '以上内容也可以通过电脑端「帮助」查看，两边保持一致。',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 11, color: Color(0xFF4A515E)),
          ),
        ],
      ),
    );
  }
}

class _Section {
  const _Section({required this.title, required this.icon, required this.items});

  final String title;
  final IconData icon;
  final List<_Item> items;
}

class _Item {
  const _Item({required this.q, required this.a});

  final String q;
  final String a;
}

class _SectionCard extends StatelessWidget {
  const _SectionCard({required this.section});

  final _Section section;

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(top: 14),
      decoration: BoxDecoration(
        color: const Color(0xFF15171C),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF232833)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 13, 14, 6),
            child: Row(
              children: [
                Icon(section.icon, size: 15, color: const Color(0xFF26B36B)),
                const SizedBox(width: 7),
                Text(
                  section.title,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: Color(0xFFE4E9F2),
                  ),
                ),
              ],
            ),
          ),
          for (var i = 0; i < section.items.length; i++)
            _HelpItem(item: section.items[i], first: i == 0),
          const SizedBox(height: 6),
        ],
      ),
    );
  }
}

class _HelpItem extends StatefulWidget {
  const _HelpItem({required this.item, this.first = false});

  final _Item item;
  final bool first;

  @override
  State<_HelpItem> createState() => _HelpItemState();
}

class _HelpItemState extends State<_HelpItem> {
  bool _open = false;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!widget.first)
          const Divider(
            height: 1,
            thickness: 1,
            color: Color(0xFF1E232C),
            indent: 14,
            endIndent: 14,
          ),
        InkWell(
          onTap: () => setState(() => _open = !_open),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(14, 11, 12, 11),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    widget.item.q,
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFFC6CEDA),
                    ),
                  ),
                ),
                Icon(
                  _open
                      ? Icons.keyboard_arrow_up_rounded
                      : Icons.keyboard_arrow_down_rounded,
                  size: 18,
                  color: const Color(0xFF6E7686),
                ),
              ],
            ),
          ),
        ),
        if (_open)
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 12),
            child: Text(
              widget.item.a,
              style: const TextStyle(
                fontSize: 12,
                height: 1.5,
                color: Color(0xFF8B94A3),
              ),
            ),
          ),
      ],
    );
  }
}
