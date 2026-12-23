import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'native_bridge.dart';

const String kUpdateApiUrl =
    'https://api.github.com/repos/zsgm-bit/SzVoxTap/releases/latest';
const String kReleasesPageUrl =
    'https://github.com/zsgm-bit/SzVoxTap/releases/latest';

class UpdateException implements Exception {
  UpdateException(this.message);

  final String message;

  @override
  String toString() => message;
}

class AppAsset {
  const AppAsset({required this.name, required this.url, this.size = 0});

  final String name;
  final String url;
  final int size;
}

class AppRelease {
  const AppRelease({
    required this.tagName,
    required this.htmlUrl,
    required this.assets,
    this.notes = '',
  });

  final String tagName;
  final String htmlUrl;
  final List<AppAsset> assets;
  final String notes;

  factory AppRelease.fromJson(Map<String, dynamic> map) {
    final tag = (map['tag_name'] ?? '').toString().trim();
    if (tag.isEmpty) {
      throw UpdateException('GitHub 返回的 Release 数据格式不正确');
    }
    final assets = <AppAsset>[];
    final rawAssets = map['assets'];
    if (rawAssets is List) {
      for (final raw in rawAssets) {
        if (raw is! Map) continue;
        final name = (raw['name'] ?? '').toString().trim();
        final url = (raw['browser_download_url'] ?? '').toString().trim();
        if (name.isEmpty || url.isEmpty) continue;
        final size = raw['size'];
        assets.add(AppAsset(
          name: name,
          url: url,
          size: size is int ? size : int.tryParse('$size') ?? 0,
        ));
      }
    }
    final html = (map['html_url'] ?? '').toString().trim();
    return AppRelease(
      tagName: tag,
      htmlUrl: html.isEmpty ? kReleasesPageUrl : html,
      assets: assets,
      notes: (map['body'] ?? '').toString(),
    );
  }
}

/// 去掉 v 前缀以及 +build / -pre 后缀，只留语义版本主体。
String normalizeVersionTag(String text) {
  var raw = text.trim();
  if (raw.startsWith('v') || raw.startsWith('V')) raw = raw.substring(1);
  final plus = raw.indexOf('+');
  if (plus >= 0) raw = raw.substring(0, plus);
  final dash = raw.indexOf('-');
  if (dash >= 0) raw = raw.substring(0, dash);
  return raw;
}

List<int> parseSemver(String text) {
  final raw = normalizeVersionTag(text);
  final parts = raw.split('.');
  final nums = <int>[];
  for (var i = 0; i < 3; i++) {
    final segment = i < parts.length ? parts[i].trim() : '';
    final match = RegExp(r'\d+').firstMatch(segment);
    nums.add(match == null ? 0 : int.parse(match.group(0)!));
  }
  return nums;
}

int compareSemver(String a, String b) {
  final pa = parseSemver(a);
  final pb = parseSemver(b);
  for (var i = 0; i < 3; i++) {
    if (pa[i] != pb[i]) return pa[i] > pb[i] ? 1 : -1;
  }
  return 0;
}

bool isNewerVersion(String latest, String current) =>
    compareSemver(latest, current) > 0;

/// 在 Release 资产中挑选 Android APK：优先正式签名包，其次 debug 包。
AppAsset? selectApkAsset(AppRelease release) {
  final apks = release.assets.where((a) {
    final n = a.name.toLowerCase();
    return n.endsWith('.apk') && n.contains('android');
  }).toList();
  if (apks.isEmpty) return null;
  final official = apks
      .where((a) => a.name.toLowerCase().contains('release'))
      .toList();
  return official.isNotEmpty ? official.first : apks.first;
}

/// 原生安装器返回状态 → 给用户看的明确结论。
/// 签名不一致是最容易被误认为「一键更新没反应」的情况（系统安装器直接拒绝）。
String installStateMessage(String state) {
  switch (state) {
    case 'started':
      return '已拉起系统安装器，请按提示完成更新';
    case 'need_permission':
      return '请在系统设置中允许「安装未知应用」，授权后返回再点「安装更新」';
    case 'signature_mismatch':
      return '安装包签名与当前版本不一致，无法覆盖安装：请先卸载当前版本，或打开发布页手动下载';
    default:
      return '安装器未启动，可打开发布页手动下载';
  }
}

bool installStateIsError(String state) =>
    state == 'signature_mismatch' || state.isEmpty;

class UpdateCheckResult {
  const UpdateCheckResult({
    required this.currentVersion,
    required this.release,
    required this.hasUpdate,
    this.asset,
  });

  final String currentVersion;
  final AppRelease release;
  final bool hasUpdate;
  final AppAsset? asset;
}

class UpdateService {
  UpdateService._();

  static final UpdateService instance = UpdateService._();

  HttpClient _newClient() =>
      HttpClient()..connectionTimeout = const Duration(seconds: 15);

  /// 读取 GitHub 最新 Release（公开 API，无需 token）。
  Future<AppRelease> fetchLatest({HttpClient? client}) async {
    final c = client ?? _newClient();
    try {
      final request = await c.getUrl(Uri.parse(kUpdateApiUrl));
      request.headers.set(HttpHeaders.userAgentHeader, 'szVoxTap-android');
      request.headers
          .set(HttpHeaders.acceptHeader, 'application/vnd.github+json');
      final resp = await request.close().timeout(const Duration(seconds: 20));
      final body = await resp.transform(utf8.decoder).join();
      if (resp.statusCode == 404) {
        throw UpdateException('仓库还没有发布任何 Release');
      }
      if (resp.statusCode != 200) {
        throw UpdateException('检查更新失败：GitHub 返回 HTTP ${resp.statusCode}');
      }
      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) {
        throw UpdateException('GitHub 返回数据无法解析');
      }
      return AppRelease.fromJson(decoded);
    } on UpdateException {
      rethrow;
    } on TimeoutException {
      throw UpdateException('连接 GitHub 超时，请检查网络');
    } on SocketException catch (e) {
      throw UpdateException('无法连接 GitHub：${e.message}');
    } on FormatException {
      throw UpdateException('GitHub 返回数据无法解析');
    } on HttpException catch (e) {
      throw UpdateException('网络错误：${e.message}');
    } finally {
      if (client == null) c.close(force: true);
    }
  }

  Future<UpdateCheckResult> check(String currentVersion,
      {HttpClient? client}) async {
    final release = await fetchLatest(client: client);
    final hasUpdate = isNewerVersion(release.tagName, currentVersion);
    return UpdateCheckResult(
      currentVersion: currentVersion,
      release: release,
      hasUpdate: hasUpdate,
      asset: hasUpdate ? selectApkAsset(release) : null,
    );
  }

  /// 下载 APK 到应用缓存目录，返回本地路径。
  /// 支持超时重试 + Range 断点续传，弱网下不会因一次卡顿清空全部进度。
  Future<String> downloadApk(
    AppRelease release,
    AppAsset asset, {
    void Function(int received, int total)? onProgress,
    HttpClient? client,
    int retries = 3,
  }) async {
    final cacheDir = await NativeBridge.instance.updateCacheDir();
    if (cacheDir.isEmpty) {
      throw UpdateException('无法获取应用缓存目录');
    }
    final dir = Directory('$cacheDir/update');
    if (!dir.existsSync()) dir.createSync(recursive: true);
    final safeTag = release.tagName.replaceAll(RegExp(r'[^0-9A-Za-z._-]'), '_');
    final file = File('${dir.path}/szVoxTap_$safeTag.apk');
    final tmp = File('${file.path}.part');
    final c = client ?? _newClient();
    UpdateException? lastError;
    try {
      for (var attempt = 0; attempt < retries; attempt++) {
        IOSink? sink;
        var got = tmp.existsSync() ? tmp.lengthSync() : 0;
        try {
          final request = await c.getUrl(Uri.parse(asset.url));
          request.headers.set(HttpHeaders.userAgentHeader, 'szVoxTap-android');
          if (got > 0) {
            request.headers.set(HttpHeaders.rangeHeader, 'bytes=$got-');
          }
          final resp = await request.close().timeout(const Duration(seconds: 60));
          if (resp.statusCode != 200 && resp.statusCode != 206) {
            throw UpdateException('下载更新失败：HTTP ${resp.statusCode}');
          }
          final append = resp.statusCode == 206 && got > 0;
          if (!append) got = 0;
          final total = got +
              (resp.contentLength > 0 ? resp.contentLength : asset.size);
          sink = append
              ? tmp.openWrite(mode: FileMode.append)
              : tmp.openWrite();
          await for (final chunk in resp) {
            sink.add(chunk);
            got += chunk.length;
            onProgress?.call(got, total);
          }
          await sink.flush();
          await sink.close();
          sink = null;
          if (got <= 0) {
            throw UpdateException('下载更新失败：文件为空');
          }
          if (file.existsSync()) file.deleteSync();
          tmp.renameSync(file.path);
          return file.path;
        } on UpdateException catch (e) {
          lastError = e;
          rethrow;
        } on TimeoutException {
          final err = UpdateException('下载超时，请检查网络后重试');
          lastError = err;
          if (attempt == retries - 1) throw err;
        } on SocketException catch (e) {
          final err = UpdateException('下载失败：${e.message}');
          lastError = err;
          if (attempt == retries - 1) throw err;
        } on HttpException catch (e) {
          final err = UpdateException('下载失败：${e.message}');
          lastError = err;
          if (attempt == retries - 1) throw err;
        } on FileSystemException catch (e) {
          final err = UpdateException('保存安装包失败：${e.message}');
          lastError = err;
          if (attempt == retries - 1) throw err;
        } finally {
          try {
            await sink?.close();
          } catch (_) {}
        }
      }
      throw lastError ?? UpdateException('下载更新失败');
    } finally {
      if (lastError != null && tmp.existsSync()) {
        try {
          tmp.deleteSync();
        } catch (_) {}
      }
      if (client == null) c.close(force: true);
    }
  }
}
