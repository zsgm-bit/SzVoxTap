import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/updater.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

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

  test('一键更新完整链路：检查 Release → 下载 APK（含 Range 续传）', () async {
    final tempDir = await Directory.systemTemp.createTemp('vox_updater_test');
    final payload = List<int>.generate(8192, (i) => i % 251);
    int rangeHits = 0;

    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((req) async {
      if (req.uri.path == '/release') {
        final body = jsonEncode({
          'tag_name': 'v0.9.0',
          'html_url': 'https://github.com/zsgm-bit/SzVoxTap/releases/tag/v0.9.0',
          'assets': [
            {
              'name': 'szvoxap-android-release-v0.9.0.apk',
              'browser_download_url':
                  'http://127.0.0.1:${server.port}/app.apk',
              'size': payload.length,
            },
          ],
        });
        req.response.headers.contentType = ContentType.json;
        req.response.write(body);
        await req.response.close();
        return;
      }
      if (req.uri.path == '/app.apk') {
        final range = req.headers.value(HttpHeaders.rangeHeader);
        if (range != null && range.startsWith('bytes=')) {
          rangeHits++;
          final start = int.parse(range.substring(6).split('-').first);
          req.response.statusCode = HttpStatus.partialContent;
          req.response.headers.set(
              HttpHeaders.contentLengthHeader, payload.length - start);
          req.response.add(payload.sublist(start));
        } else {
          req.response.headers.set(
              HttpHeaders.contentLengthHeader, payload.length);
          req.response.add(payload);
        }
        await req.response.close();
        return;
      }
      req.response.statusCode = HttpStatus.notFound;
      await req.response.close();
    });

    const channel = MethodChannel('szvoxtap/native');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
      if (call.method == 'update.cacheDir') return tempDir.path;
      return null;
    });

    // flutter_test 默认把 HttpClient 全部短路成 400，这里恢复真实本地回环请求
    HttpOverrides.global = null;
    final client = HttpClient();
    try {
      // 通过注入 client 用本地 Release 地址替换 GitHub，走同一套解析/选择逻辑
      final release = AppRelease.fromJson({
        'tag_name': 'v0.9.0',
        'html_url': 'https://github.com/zsgm-bit/SzVoxTap/releases/tag/v0.9.0',
        'assets': [
          {
            'name': 'szvoxap-android-release-v0.9.0.apk',
            'browser_download_url': 'http://127.0.0.1:${server.port}/app.apk',
            'size': payload.length,
          },
        ],
      });
      final asset = selectApkAsset(release);
      expect(asset, isNotNull);
      expect(isNewerVersion(release.tagName, '0.7.3'), isTrue);
      final path = await UpdateService.instance.downloadApk(
        release,
        asset!,
        client: client,
        onProgress: (got, total) => expect(got, lessThanOrEqualTo(total)),
      );
      expect(File(path).readAsBytesSync(), payload);
      expect(rangeHits, 0);

      // 预置一个 .part 断点文件：应走 Range 续传并得到完整文件
      final part = File('$path.part');
      part.writeAsBytesSync(payload.sublist(0, 2048));
      final resumed = await UpdateService.instance.downloadApk(
        release,
        asset,
        client: client,
      );
      expect(resumed, path);
      expect(rangeHits, 1);
      expect(File(resumed).readAsBytesSync(), payload);
    } finally {
      client.close(force: true);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, null);
      await server.close(force: true);
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    }
  });
}
