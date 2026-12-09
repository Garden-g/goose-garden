import 'package:flutter_test/flutter_test.dart';
import 'package:goose_app/plan.dart';

void main() {
  test('empty week and maximum Chinese plan round trip', () {
    final empty = List.generate(7, (_) => <String>[]);
    expect(decodePlan(encodePlan(empty)), empty);
    final maximum = List.generate(7, (_) => List.generate(6, (_) => '鹅' * 16));
    final bytes = encodePlan(maximum);
    expect(bytes.length, 2066);
    expect(decodePlan(bytes), maximum);
    for (var i = 0; i < bytes.length; i++) {
      expect(() => decodePlan(bytes.sublist(0, i)), throwsFormatException);
    }
    expect(() => decodePlan([...bytes, 0]), throwsFormatException);
  });
  test('invalid names, controls and malformed utf8 rejected', () {
    for (final name in ['', ' ', 'a\nb', 'a' * 17]) {
      expect(
        () => encodePlan(List.generate(7, (_) => [name])),
        throwsFormatException,
      );
    }
    expect(
      () => decodePlan([1, 1, 2, 0xc0, 0xaf, 0, 0, 0, 0, 0, 0]),
      throwsFormatException,
    );
    expect(() => decodePlan([1, 7, 0, 0, 0, 0, 0, 0]), throwsFormatException);
  });
  test('hash and hex vectors agree with firmware', () {
    expect(planHash('hello'.codeUnits), 0x4f9f2cab);
    expect(hexDecode(hexEncode([0, 127, 255])), [0, 127, 255]);
    expect(() => hexDecode('a'), throwsFormatException);
    expect(() => hexDecode('zz'), throwsFormatException);
  });
}
