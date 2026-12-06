// Screen-reader and low-vision rules for the app: what TalkBack / VoiceOver is told, what they can activate,
// how big the targets are, and whether the colours can be seen. Cortex's owners are blind, so these are not extras.
import 'dart:ui' show Tristate;

import 'package:cortex_app/main.dart';
import 'package:cortex_app/services.dart';
import 'package:cortex_app/theme.dart';
import 'package:cortex_app/ui.dart';
import 'package:cortex_app/widgets.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

Widget _host(Widget child) => MaterialApp(theme: Cx.theme(), home: Scaffold(body: Center(child: child)));

double _lum(Color c) => c.computeLuminance();
double _ratio(Color a, Color b) {
  final x = _lum(a), y = _lum(b);
  return (x > y ? x + .05 : y + .05) / (x > y ? y + .05 : x + .05);
}

Future<Harness> _boot(WidgetTester t, {bool paired = true}) async {
  t.view.physicalSize = const Size(390, 844) * 3;
  t.view.devicePixelRatio = 3;
  addTearDown(t.view.reset);
  final h = Harness()
    ..gw.devices = paired
        ? [
            {'id': 'd1', 'label': 'My Cortex', 'online': true, 'battery_pct': 82, 'firmware': '1.2.0', 'tier': 'STABLE'}
          ]
        : [];
  await h.store.write('intro_seen', '1');
  await h.store.write('token', 'tok');
  await h.session.start();
  await t.pumpWidget(CortexApp(session: h.session));
  await t.pumpAndSettle();
  return h;
}

Future<void> _press(WidgetTester t, String text) async {
  await t.ensureVisible(find.text(text).last);
  await t.pumpAndSettle();
  await t.tap(find.text(text).last);
  await t.pumpAndSettle();
}

void main() {
  tearDown(() => Cx.high = false);

  group('every control can be activated by a screen reader, not only by a finger', () {
    // A button drawn with CxPress and wrapped in labelled semantics used to expose a label and "button" but no
    // tap action, so Switch Access and Voice Access could not press it and TalkBack had to guess a touch point.
    Future<void> check(WidgetTester t, Widget w, String label, int Function() count) async {
      final h = t.ensureSemantics();
      await t.pumpWidget(_host(w));
      final node = find.semantics.byLabel(label).evaluate().single;
      expect(node.getSemanticsData().hasAction(SemanticsAction.tap), isTrue, reason: '$label has no tap action');
      t.semantics.tap(find.semantics.byLabel(label));
      await t.pump();
      expect(count(), 1, reason: '$label did not react to the semantic tap');
      h.dispose();
    }

    testWidgets('CxButton', (t) async {
      var n = 0;
      await check(t, CxButton('Save height', onTap: () => n++), 'Save height', () => n);
    });
    testWidgets('CxLink', (t) async {
      var n = 0;
      await check(t, CxLink('Skip', onTap: () => n++), 'Skip', () => n);
    });
    testWidgets('CxRow', (t) async {
      var n = 0;
      await check(t, CxRow('Things Cortex remembers', detail: 'Keys', onTap: () => n++), 'Things Cortex remembers, Keys', () => n);
    });
    testWidgets('CxRound', (t) async {
      var n = 0;
      await check(t, CxRound(label: 'Hear my status', onTap: () => n++, child: const Icon(Icons.volume_up)), 'Hear my status', () => n);
    });
    testWidgets('CxTile with onTap', (t) async {
      var n = 0;
      await check(t, CxTile(semanticLabel: 'Open the map', onTap: () => n++, child: const Text('Map')), 'Open the map', () => n);
    });
    testWidgets('CxChoice', (t) async {
      var n = 0;
      await check(t, CxChoice<int>(label: 'Speed', options: const {1: 'Slow', 2: 'Fast'}, value: 1, onChanged: (_) => n++), 'Fast', () => n);
    });
    testWidgets('CxSegmented', (t) async {
      var n = 0;
      await check(t, CxSegmented(label: 'Side', options: const ['Owner', 'Companion'], index: 0, onChanged: (_) => n++), 'Companion', () => n);
    });
    testWidgets('CxSwitch', (t) async {
      var n = 0;
      await check(t, CxSwitch(label: 'Incoming calls', value: false, onChanged: (_) => n++), 'Incoming calls', () => n);
    });
    testWidgets('CxCheck', (t) async {
      var n = 0;
      await check(t, CxCheck(label: 'I agree', value: false, onChanged: (_) => n++), 'I agree', () => n);
    });
    testWidgets('a busy or disabled CxButton is not pressable and says so', (t) async {
      final h = t.ensureSemantics();
      await t.pumpWidget(_host(const CxButton('Save', onTap: null)));
      final d = find.semantics.byLabel('Save').evaluate().single.getSemanticsData();
      expect(d.hasAction(SemanticsAction.tap), isFalse);
      expect(d.flagsCollection.isEnabled, Tristate.isFalse);
      await t.pumpWidget(_host(CxButton('Save', busy: true, onTap: () {})));
      await t.pump();
      expect(find.semantics.byLabel('Save, working'), findsOne);
      h.dispose();
    });
  });

  group('text fields are named', () {
    testWidgets('the box carries its label, and the picture of the label is not read twice', (t) async {
      final h = t.ensureSemantics();
      await t.pumpWidget(_host(CxField(label: "Owner's height in cm", controller: TextEditingController(), hint: 'For example 165')));
      final node = t.getSemantics(find.byType(TextField));
      expect(node.label, contains("Owner's height in cm"));
      expect(find.semantics.byLabel("OWNER'S HEIGHT IN CM"), findsNothing);
      h.dispose();
    });
  });

  group('colours can be seen', () {
    test('text is at least 4.5:1 on the ground and on cards, in both contrast modes', () {
      for (final high in [false, true]) {
        Cx.high = high;
        for (final bg in [Cx.ground, Cx.surface]) {
          for (final fg in [Cx.text, Cx.mutedC, Cx.faintC, Cx.accent, Cx.danger]) {
            expect(_ratio(fg, bg), greaterThanOrEqualTo(4.5), reason: '$fg on $bg (high contrast: $high)');
          }
        }
        expect(_ratio(Cx.text, Cx.chipFill), greaterThanOrEqualTo(4.5));
        expect(_ratio(Cx.ground, Cx.accent), greaterThanOrEqualTo(4.5));
      }
    });

    test('the edge of a field, and of an outlined button, is at least 3:1 against the page', () {
      for (final high in [false, true]) {
        Cx.high = high;
        expect(_ratio(Cx.outlineC, Cx.ground), greaterThanOrEqualTo(3), reason: 'outline, high contrast: $high');
        expect(_ratio(Cx.outlineC, Cx.surface), greaterThanOrEqualTo(3), reason: 'outline on cards, high contrast: $high');
        expect(_ratio(Cx.danger, Cx.ground), greaterThanOrEqualTo(3));
      }
    });
  });

  group('screens', () {
    testWidgets('Home: every control is 48dp or more and has a name', (t) async {
      final h = t.ensureSemantics();
      await _boot(t);
      await expectLater(t, meetsGuideline(androidTapTargetGuideline));
      await expectLater(t, meetsGuideline(labeledTapTargetGuideline));
      h.dispose();
    });

    testWidgets('Settings and Things Cortex remembers: sizes, names, and the screen announces itself', (t) async {
      final h = t.ensureSemantics();
      final box = await _boot(t);
      box.link.memory.add(const MemoryItem('water bottle', 'blue metal with a dented lid'));
      await t.tap(find.bySemanticsLabel(RegExp(r'^Settings(, current)?$')));
      await t.pumpAndSettle();
      await expectLater(t, meetsGuideline(androidTapTargetGuideline));
      await expectLater(t, meetsGuideline(labeledTapTargetGuideline));
      await _press(t, 'Things Cortex remembers');
      // opening the screen names it, so focus does not start on "Back" with no context
      final named = find.semantics.byFlag(SemanticsFlag.namesRoute).evaluate().where((n) => n.label.contains('Things Cortex remembers'));
      expect(named, isNotEmpty);
      // the item reads as one thing, then offers its own Remove button
      expect(find.semantics.byLabel('Water bottle, blue metal with a dented lid'), findsOne);
      expect(find.semantics.byLabel('Remove water bottle'), findsOne);
      await expectLater(t, meetsGuideline(androidTapTargetGuideline));
      await expectLater(t, meetsGuideline(labeledTapTargetGuideline));
      // an error is announced as it appears
      await _press(t, 'Add item');
      final err = find.semantics.byLabel('Type a name first, like water bottle.').evaluate().single;
      expect(err.getSemanticsData().flagsCollection.isLiveRegion, isTrue);
      h.dispose();
    });

    testWidgets('Setup height step: named, the field has its label, and the eye height is a live region', (t) async {
      final h = t.ensureSemantics();
      final box = await _boot(t, paired: false);
      box.link.st = LinkState.connectedOnline;
      await _press(t, 'SET UP GLASSES');
      await _press(t, 'Start with my helper');
      await _press(t, 'Start step 1');
      await t.enterText(find.byType(TextField), 'K7QM-4TXD');
      await _press(t, 'Pair glasses');
      await _press(t, 'Yes, that is my box');
      await _press(t, 'Setting up? Continue to step 4');
      expect(find.semantics.byFlag(SemanticsFlag.namesRoute).evaluate().where((n) => n.label.contains('How tall')), isNotEmpty);
      expect(t.getSemantics(find.byType(TextField)).label, contains("Owner's height in cm"));
      await t.enterText(find.byType(TextField), '170');
      await t.pump();
      final live = find.semantics.byLabel(RegExp('Eye height about 1.59 m')).evaluate().single;
      expect(live.getSemanticsData().flagsCollection.isLiveRegion, isTrue);
      await expectLater(t, meetsGuideline(androidTapTargetGuideline));
      await expectLater(t, meetsGuideline(labeledTapTargetGuideline));
      h.dispose();
    });
  });
  announceTests();
}

void announceTests() {
  testWidgets('announce() sends the text to the platform when announcements are supported', (t) async {
    final sent = <Object?>[];
    t.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(SystemChannels.accessibility, (m) async {
      sent.add(m);
      return null;
    });
    addTearDown(() => t.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(SystemChannels.accessibility, null));
    late BuildContext ctx;
    await t.pumpWidget(MediaQuery(
      data: const MediaQueryData(supportsAnnounce: true),
      child: Directionality(textDirection: TextDirection.ltr, child: Builder(builder: (c) { ctx = c; return const SizedBox(); })),
    ));
    announce(ctx, 'Step 2 of 4. Know what is ahead');
    await t.pump();
    expect(sent.length, 1);
    expect(sent.single.toString(), contains('Step 2 of 4. Know what is ahead'));
  });

  testWidgets('announce() stays quiet where the platform has no announcements', (t) async {
    final sent = <Object?>[];
    t.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(SystemChannels.accessibility, (m) async {
      sent.add(m);
      return null;
    });
    addTearDown(() => t.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(SystemChannels.accessibility, null));
    late BuildContext ctx;
    await t.pumpWidget(MediaQuery(
      data: const MediaQueryData(),
      child: Directionality(textDirection: TextDirection.ltr, child: Builder(builder: (c) { ctx = c; return const SizedBox(); })),
    ));
    announce(ctx, 'hello');
    await t.pump();
    expect(sent, isEmpty);
  });
}
