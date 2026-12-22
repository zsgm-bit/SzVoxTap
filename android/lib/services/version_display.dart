/// 版本号展示工具。
///
/// split-per-abi 构建时 Flutter Gradle 插件会自动给 versionCode 加上
/// 1000 × ABI 序号（armeabi-v7a=1、arm64-v8a=2、x86_64=4），例如 pubspec
/// `0.7.3+6` 在 arm64 分包里读出来的 buildNumber 是 2006。界面只展示
/// pubspec 的基础构建号，避免出现「0.7.3+2006」这种和版本对不上的数字。
library;

/// 去掉 split-per-abi 的 ABI 序号，取回 pubspec 里的基础构建号。
String baseBuildNumber(String raw) {
  final text = raw.trim();
  final n = int.tryParse(text);
  if (n == null) return text;
  if (n >= 1000 && n % 1000 != 0) return '${n % 1000}';
  return '$n';
}

/// 界面显示的版本串：`0.7.3+6 (20261222155323)`；无构建时间戳时为 `0.7.3+6`。
String formatAppVersion({
  required String version,
  required String rawBuildNumber,
  String buildTag = '',
}) {
  final base = '$version+${baseBuildNumber(rawBuildNumber)}';
  final tag = buildTag.trim();
  return tag.isEmpty ? base : '$base ($tag)';
}
