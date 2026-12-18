import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/updater.dart';

void main() {
  test('语义版本解析与比较：忽略 v 前缀与构建元数据', () {
    expect(parseSemver('v0.6.0'), [0, 6, 0]);
    expect(parseSemver('0.7'), [0, 7, 0]);
    expect(parseSemver('1.2.3+45'), [1, 2, 3]);
    expect(parseSemver('1.2.3-beta.1'), [1, 2, 3]);
    expect(normalizeVersionTag('v0.6.0+2'), '0.6.0');

    expect(isNewerVersion('v0.7.0', '0.6.0'), isTrue);
    expect(isNewerVersion('v0.6.0', '0.6.0'), isFalse);
    expect(isNewerVersion('v0.5.9', '0.6.0'), isFalse);
    expect(isNewerVersion('v0.10.0', 'v0.9.9'), isTrue);
    expect(compareSemver('0.6.0', '0.6.0'), 0);
    expect(compareSemver('0.6.1', '0.6.0'), 1);
    expect(compareSemver('0.5.9', '0.6.0'), -1);
  });

  test('解析 Release JSON 与资产列表', () {
    final release = AppRelease.fromJson({
      'tag_name': 'v0.7.0',
      'html_url': 'https://github.com/zsgm-bit/SzVoxTap/releases/tag/v0.7.0',
      'body': '修复版本号显示与自动更新',
      'assets': [
        {
          'name': 'szvoxap-windows.zip',
          'browser_download_url': 'https://x/win.zip',
          'size': 100,
        },
        {
          'name': 'szvoxap-android-debug-v0.7.0.apk',
          'browser_download_url': 'https://x/debug.apk',
          'size': 50,
        },
        {
          'name': 'szvoxap-android-release-v0.7.0.apk',
          'browser_download_url': 'https://x/release.apk',
        },
        {'name': '', 'browser_download_url': 'https://x/empty'},
        'not-a-map',
      ],
    });
    expect(release.tagName, 'v0.7.0');
    expect(release.notes, contains('自动更新'));
    expect(release.assets.length, 3);
    expect(release.assets.last.size, 0);
  });

  test('安装器状态映射：签名不一致必须给出明确原因', () {
    expect(installStateMessage('started'), contains('系统安装器'));
    expect(installStateMessage('need_permission'), contains('安装未知应用'));
    expect(installStateMessage('signature_mismatch'), contains('签名'));
    expect(installStateMessage('signature_mismatch'), contains('卸载'));
    expect(installStateMessage(''), contains('打开发布页'));

    expect(installStateIsError('started'), isFalse);
    expect(installStateIsError('need_permission'), isFalse);
    expect(installStateIsError('signature_mismatch'), isTrue);
    expect(installStateIsError(''), isTrue);
  });

  test('缺少 tag_name 时抛出 UpdateException', () {
    expect(
      () => AppRelease.fromJson({'assets': []}),
      throwsA(isA<UpdateException>()),
    );
  });

  test('APK 资产选择：优先 release 包，其次 debug 包，忽略非 Android 资产', () {
    final release = AppRelease.fromJson({
      'tag_name': 'v0.7.0',
      'html_url': 'https://x/release',
      'assets': [
        {'name': 'szvoxap-windows.zip', 'browser_download_url': 'https://x/win.zip'},
        {'name': 'other-release.apk', 'browser_download_url': 'https://x/other.apk'},
        {'name': 'szvoxap-android-debug-v0.7.0.apk', 'browser_download_url': 'https://x/debug.apk'},
        {'name': 'szvoxap-android-release-v0.7.0.apk', 'browser_download_url': 'https://x/release.apk'},
      ],
    });
    final asset = selectApkAsset(release);
    expect(asset, isNotNull);
    expect(asset!.name, 'szvoxap-android-release-v0.7.0.apk');
    expect(asset.url, 'https://x/release.apk');

    final debugOnly = AppRelease.fromJson({
      'tag_name': 'v0.7.0',
      'assets': [
        {'name': 'szvoxap-android-debug-v0.7.0.apk', 'browser_download_url': 'https://x/debug.apk'},
      ],
    });
    expect(selectApkAsset(debugOnly)!.name, 'szvoxap-android-debug-v0.7.0.apk');

    final none = AppRelease.fromJson({
      'tag_name': 'v0.7.0',
      'assets': [
        {'name': 'szvoxap-windows.zip', 'browser_download_url': 'https://x/win.zip'},
      ],
    });
    expect(selectApkAsset(none), isNull);
  });
}
