import 'dart:convert';
import 'dart:io';

import 'package:cortex_app/box_link.dart';
import 'package:cortex_app/session.dart';
import 'package:flutter_test/flutter_test.dart';

/// Run by core/tests/test_phone_fit_memory_cross.py against the REAL Python phone link, safety config writer and
/// memory store (not a fake box). It sets CORTEX_BOX_PORT and CORTEX_BOX_SECRET (base64); without them it is skipped.
void main() {
  final env = Platform.environment;
  final port = int.tryParse(env['CORTEX_BOX_PORT'] ?? '');
  final secret = env['CORTEX_BOX_SECRET'];

  test('fitting and the memory screen work against the real box', () async {
    final store = MemoryStore();
    await store.write('box_link_secret', secret!);
    final link = BoxLink(store, find: () async => (address: InternetAddress.loopbackIPv4, port: port!));
    // eye height: a whole-number double (2.0) must sign the same on both sides
    expect(await link.setEyeHeight(2.0), isTrue);
    expect(await link.setEyeHeight(1.59), isTrue);
    expect(await link.setEyeHeight(0.5), isFalse); // the box refuses an impossible height
    final items = await link.memoryItems();
    expect(items, isNotNull);
    expect(items!.where((i) => i.builtin).map((i) => i.name), containsAll(['keys', 'wallet', 'phone']));
    expect(await link.addMemoryItem('Water bottle', 'blue metal'), isNull);
    expect(await link.addMemoryItem('keys', ''), contains('already an item'));
    expect(await link.removeMemoryItem('keys'), contains('built in'));
    expect(await link.removeMemoryItem('umbrella'), isNull);
    final after = await link.memoryItems();
    final mine = after!.where((i) => !i.builtin).toList();
    expect(mine.map((i) => i.name), ['water bottle']);
    expect(mine.single.details, 'blue metal');
    expect(await link.forgetMemory(), isNull);
    stdout.writeln('CROSS-OK ${jsonEncode({'items': after.length})}');
  }, skip: port == null || secret == null ? 'run from core/tests/test_phone_fit_memory_cross.py' : false);
}
