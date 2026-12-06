import 'package:flutter/material.dart';

import 'api.dart';
import 'box_link.dart';
import 'location_stream.dart';
import 'scope.dart';
import 'screens/calls.dart';
import 'screens/companion.dart';
import 'screens/owner.dart';
import 'screens/people.dart';
import 'screens/settings.dart';
import 'session.dart';
import 'shell_nav.dart';
export 'shell_nav.dart';
import 'theme.dart';
import 'ui.dart';
import 'widgets.dart';

const _labels = {AppTab.home: 'Home', AppTab.people: 'My people', AppTab.following: 'Following', AppTab.settings: 'Settings'};
const _icons = {
  AppTab.home: Icons.home_outlined,
  AppTab.people: Icons.groups_outlined,
  AppTab.following: Icons.place_outlined,
  AppTab.settings: Icons.tune,
};

/// Tabs for the side the person is on (APP-PLAN 8): owner Home, My people, [Following], Settings;
/// companion Following, Settings.
List<AppTab> tabsFor(Session s) {
  if (s.side == Side.companion) return [AppTab.following, AppTab.settings];
  return [AppTab.home, AppTab.people, if (s.canCompanion) AppTab.following, AppTab.settings];
}

class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> with Ticker<Shell> {
  AppTab? current;
  String? ringing; // call id already shown, so one call opens one screen
  LocationStreamer? _gps; // phone GPS -> glasses for navigation, while the owner's app is open

  @override
  void initState() {
    super.initState();
    tickEvery(const Duration(seconds: 4), _checkInbox);
    ShellNav.request.addListener(_onRequest);
    WidgetsBinding.instance.addPostFrameCallback((_) => _startGps());
  }

  void _startGps() {
    if (!mounted) return;
    final s = SessionScope.of(context);
    final link = s.services.link;
    if (s.side == Side.companion || link is! BoxLink) return; // only the owner's phone, on a real cable link
    _gps = LocationStreamer(link.locationSession, phonePositions)..start();
  }

  void _onRequest() {
    final t = ShellNav.request.value;
    if (t == null) return;
    ShellNav.request.value = null;
    final s = SessionScope.of(context);
    if (t == AppTab.following && s.side != Side.companion && s.canCompanion) s.switchSide(Side.companion);
    if ((t == AppTab.home || t == AppTab.people) && s.side == Side.companion && s.canOwner) s.switchSide(Side.owner);
    setState(() => current = t);
  }

  @override
  void dispose() {
    ShellNav.request.removeListener(_onRequest);
    _gps?.stop();
    super.dispose();
  }

  Future<void> _checkInbox() async {
    final s = SessionScope.of(context);
    final t = s.token;
    if (t == null || !s.prefs.incomingCalls) return;
    try {
      final inbox = await s.api.inbox(t);
      final c = inbox.where((x) => x.state == 'ringing').toList();
      if (c.isNotEmpty && c.first.id != ringing && mounted) {
        ringing = c.first.id;
        push(context, IncomingCallScreen(call: c.first));
      }
    } on ApiException {
      // offline or signed out: the session handles the second case
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = SessionScope.of(context);
    final tabs = tabsFor(s);
    if (current == null || !tabs.contains(current)) current = tabs.first;
    final tab = current!;
    final index = tabs.indexOf(tab);
    final page = switch (tab) {
      AppTab.home => const HomeScreen(),
      AppTab.people => const PeopleScreen(),
      AppTab.following => const FollowingScreen(),
      AppTab.settings => const SettingsScreen(),
    };
    return Scaffold(
      body: Stack(children: [
        // Tabs cross-fade with a short lift; each tab's blocks then rise in (CxScreen).
        Positioned.fill(
          child: AnimatedSwitcher(
            duration: Mo.reduced(context) ? Duration.zero : Mo.base,
            switchInCurve: Mo.emphasized,
            switchOutCurve: Mo.accelerate,
            transitionBuilder: (child, a) => FadeTransition(opacity: a, child: child),
            child: KeyedSubtree(key: ValueKey(tab), child: page),
          ),
        ),
        Positioned(
          left: 0,
          right: 0,
          bottom: 16,
          child: SafeArea(
            top: false,
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: Cx.maxContent),
                child: Padding(
                  padding: EdgeInsets.symmetric(horizontal: Cx.margin),
                  child: _Nav(tabs: tabs, index: index, onTap: (i) => setState(() => current = tabs[i])),
                ),
              ),
            ),
          ),
        ),
      ]),
    );
  }
}

/// The floating nav: the yellow pill slides and stretches to the chosen tab, its label fades in.
class _Nav extends StatelessWidget {
  const _Nav({required this.tabs, required this.index, required this.onTap});
  final List<AppTab> tabs;
  final int index;
  final ValueChanged<int> onTap;
  static const _on = 23.0, _off = 10.0; // width shares: chosen tab vs the others

  @override
  Widget build(BuildContext context) => Container(
        height: 64,
        padding: const EdgeInsets.all(6),
        decoration: BoxDecoration(
          color: Cx.surface,
          borderRadius: BorderRadius.circular(32),
          border: Border.all(color: Cx.lineC),
          boxShadow: const [BoxShadow(color: Color(0x99000000), blurRadius: 24, offset: Offset(0, 8))],
        ),
        child: LayoutBuilder(builder: (context, box) {
          final unit = box.maxWidth / (_on + _off * (tabs.length - 1));
          double left(int i) => unit * _off * i; // tabs before the chosen one are all "off" width
          return Stack(children: [
            AnimatedPositioned(
              duration: Mo.of(context, Mo.slow),
              curve: Mo.emphasized,
              left: left(index) + 2,
              width: unit * _on - 4,
              top: 0,
              bottom: 0,
              child: Container(decoration: BoxDecoration(color: Cx.accent, borderRadius: BorderRadius.circular(26))),
            ),
            Row(children: [
              for (var i = 0; i < tabs.length; i++)
                AnimatedContainer(
                  duration: Mo.of(context, Mo.slow),
                  curve: Mo.emphasized,
                  width: unit * (i == index ? _on : _off),
                  child: Semantics(
                    button: true,
                    selected: i == index,
                    label: '${_labels[tabs[i]]}${i == index ? ', current' : ''}',
                    excludeSemantics: true,
                    onTap: () => onTap(i),
                    child: CxPress(
                      onTap: () => onTap(i),
                      scale: .92,
                      child: Container(
                        height: 52,
                        color: Colors.transparent,
                        padding: const EdgeInsets.symmetric(horizontal: 6),
                        child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                          TweenAnimationBuilder<Color?>(
                            tween: ColorTween(end: i == index ? Cx.ground : Cx.faintC),
                            duration: Mo.of(context, Mo.base),
                            builder: (context, c, _) => Icon(_icons[tabs[i]], size: 22, color: c),
                          ),
                          Flexible(
                            child: AnimatedSize(
                              duration: Mo.of(context, Mo.slow),
                              curve: Mo.emphasized,
                              child: i == index
                                  ? CxAppear(
                                      key: ValueKey(tabs[i]),
                                      size: false,
                                      dy: 0,
                                      delay: const Duration(milliseconds: 80),
                                      child: Padding(
                                        padding: const EdgeInsets.only(left: 6),
                                        child: Text(_labels[tabs[i]]!,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            softWrap: false,
                                            textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.3),
                                            style: const TextStyle(
                                                fontFamily: 'SpaceGrotesk', fontSize: 14, fontWeight: FontWeight.w700, color: Cx.ground)),
                                      ),
                                    )
                                  : const SizedBox(height: 1),
                            ),
                          ),
                        ]),
                      ),
                    ),
                  ),
                ),
            ]),
          ]);
        }),
      );
}
