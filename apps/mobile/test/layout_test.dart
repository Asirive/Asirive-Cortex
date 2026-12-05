// Every main screen must lay out without overflow on a small phone, a big phone, and with larger text.
// An overflow is reported as a FlutterError, which fails the test on its own.
import 'package:cortex_app/main.dart';
import 'package:cortex_app/services.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

const _phones = {
  'small 320x568': Size(320, 568),
  'mid 360x780': Size(360, 780),
  'large 430x932': Size(430, 932),
};

Future<Harness> _boot(WidgetTester t, Size size, double text, {bool signedIn = true, bool intro = true, bool paired = true}) async {
  t.view.physicalSize = size * 3;
  t.view.devicePixelRatio = 3;
  t.platformDispatcher.textScaleFactorTestValue = text;
  addTearDown(t.view.reset);
  addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
  final h = Harness()
    ..gw.devices = [
      {'id': 'd1', 'label': 'My Cortex', 'online': true, 'battery_pct': 82, 'firmware': '1.2.0', 'tier': 'STABLE'}
    ]
    ..gw.owned = [
      {'id': 'l1', 'companion': 'u2', 'label': 'Hui Min Tan-Abdullah', 'state': 'active', 'grant_location': true, 'grant_call': true},
      {'id': 'l2', 'companion': 'u3', 'label': 'Uncle Ben', 'state': 'pending', 'grant_location': false, 'grant_call': false},
    ];
  if (!paired) h.gw.devices = [];
  if (intro) await h.store.write('intro_seen', '1');
  if (signedIn) await h.store.write('token', 'tok');
  await h.session.start();
  await t.pumpWidget(CortexApp(session: h.session));
  await t.pumpAndSettle();
  return h;
}

Future<void> _tab(WidgetTester t, String label) async {
  await t.tap(find.bySemanticsLabel(RegExp('^$label(, current)?\$')));
  await t.pumpAndSettle();
}

/// Scrolls to a button first: on a 568-tall phone the bottom buttons can sit below the fold.
Future<void> _press(WidgetTester t, String text) async {
  await t.ensureVisible(find.text(text).last);
  await t.pumpAndSettle();
  await t.tap(find.text(text).last);
  await t.pumpAndSettle();
}

void main() {
  for (final e in _phones.entries) {
    for (final text in const [1.0, 1.3]) {
      final name = '${e.key}, text ${text}x';

      testWidgets('$name: owner tabs lay out', (t) async {
        await _boot(t, e.value, text);
        expect(find.text('WELCOME'), findsOneWidget);
        await _tab(t, 'My people');
        expect(find.text('Hui Min Tan-Abdullah'), findsOneWidget);
        await _tab(t, 'Settings');
        await _press(t, 'Voice, sound and text');
        expect(find.text('Haptic strength'), findsWidgets);
      });

      testWidgets('$name: intro and welcome lay out', (t) async {
        await _boot(t, e.value, text, signedIn: false, intro: false);
        for (var i = 0; i < 3; i++) {
          await _press(t, 'Next');
        }
        await _press(t, 'Get started');
        expect(find.text('Create an account'), findsOneWidget);
        await _press(t, 'Sign in');
        expect(find.text('Forgot your password?'), findsOneWidget);
      });

      testWidgets('$name: things Cortex remembers lays out', (t) async {
        final h = await _boot(t, e.value, text);
        h.link.memory.add(const MemoryItem('water bottle', 'blue metal with a dented lid and a sticker'));
        await _tab(t, 'Settings');
        await _press(t, 'Things Cortex remembers');
        expect(find.text('Add item'), findsOneWidget);
      });

      testWidgets('$name: setup height step lays out', (t) async {
        final h = await _boot(t, e.value, text, paired: false);
        h.link.st = LinkState.connectedOnline;
        await _press(t, 'SET UP GLASSES');
        await _press(t, 'Start with my helper');
        await _press(t, 'Start step 1');
        await t.enterText(find.byType(TextField), 'K7QM-4TXD');
        await _press(t, 'Pair glasses');
        await _press(t, 'Yes, that is my box');
        await _press(t, 'Setting up? Continue to step 4');
        expect(find.text('Save height'), findsOneWidget);
        await t.enterText(find.byType(TextField), '170');
        await t.pump();
        expect(find.textContaining('1.59 m'), findsOneWidget);
      });

      testWidgets('$name: my location map lays out', (t) async {
        await _boot(t, e.value, text);
        await _press(t, 'My location');
        expect(find.text('Say where I am'), findsOneWidget);
      });
    }
  }
}
