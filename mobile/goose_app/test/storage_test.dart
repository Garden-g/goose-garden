import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:goose_app/goose_controller.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test(
    'save retries initialization and draft survives a new controller',
    () async {
      SharedPreferences.setMockInitialValues({});
      final first = GooseController();
      // 模拟最初初始化尚未完成：保存会重新取得存储，而不是抛内部 LOCAL_SAVE 错误码。
      first.plan[0] = ['保湿霜'];
      await first.saveLocal();
      final reopened = GooseController();
      await reopened.initialize();
      expect(reopened.hasLocal, isTrue);
      expect(reopened.plan[0], ['保湿霜']);
      expect(reopened.error, isEmpty);
      first.dispose();
      reopened.dispose();
    },
  );
}
