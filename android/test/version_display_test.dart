import 'package:flutter_test/flutter_test.dart';
import 'package:szvoxtap_app/services/version_display.dart';

void main() {
  group('baseBuildNumber', () {
    test('整包构建：原样返回 pubspec 构建号', () {
      expect(baseBuildNumber('6'), '6');
      expect(baseBuildNumber('5'), '5');
    });

    test('split-per-abi：去掉 1000×ABI 序号', () {
      expect(baseBuildNumber('1006'), '6'); // armeabi-v7a
      expect(baseBuildNumber('2006'), '6'); // arm64-v8a
      expect(baseBuildNumber('4006'), '6'); // x86_64
    });

    test('非数字或空串原样返回', () {
      expect(baseBuildNumber('abc'), 'abc');
      expect(baseBuildNumber(''), '');
    });
  });

  group('formatAppVersion', () {
    test('带构建时间戳（与安装包文件名一致）', () {
      expect(
        formatAppVersion(
          version: '0.7.3',
          rawBuildNumber: '2006',
          buildTag: '20261222155323',
        ),
        '0.7.3+6 (20261222155323)',
      );
    });

    test('无构建时间戳只显示版本+构建号', () {
      expect(
        formatAppVersion(version: '0.7.3', rawBuildNumber: '6'),
        '0.7.3+6',
      );
    });
  });
}
