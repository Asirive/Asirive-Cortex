import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';

import '../api.dart';
import '../map.dart';
import '../services.dart';
import '../scope.dart';
import '../theme.dart';
import '../ui.dart';
import '../widgets.dart';
import 'calls.dart';
import 'invite.dart';
import 'people.dart';

class FollowingScreen extends StatefulWidget {
  const FollowingScreen({super.key});
  @override
  State<FollowingScreen> createState() => _FollowingScreenState();
}

class _FollowingScreenState extends State<FollowingScreen> {
  final ages = <String, DateTime?>{}; // owner id -> last seen

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final s = SessionScope.of(context);
      await s.refresh();
      for (final f in s.links.watching.where((f) => f.location)) {
        try {
          final p = await s.api.locationOf(s.token!, f.ownerId);
          if (mounted) setState(() => ages[f.ownerId] = p.at);
        } on ApiException {
          if (mounted) setState(() => ages[f.ownerId] = null);
        }
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = SessionScope.of(context);
    final note = s.inviteNote;
    final list = s.links.watching;
    return CxScreen(tab: true, onRefresh: s.refresh, children: [
      const CxTop(back: false, lead: CxTitle('Following', size: 36, height: 1.05)),
      const CxText('You only see what each person allowed.'),
      if (note != null)
        CxTile(
            child: Row(children: [
          Expanded(child: Text(note, style: Cx.body.copyWith(color: Cx.text))),
          Semantics(button: true, label: 'Dismiss', excludeSemantics: true, onTap: () => setState(() => s.inviteNote = null), child: CxPress(onTap: () => setState(() => s.inviteNote = null), child: SizedBox(width: 48, height: 48, child: Icon(Icons.close, size: 20, color: Cx.faintC)))),
        ])),
      if (list.isEmpty) const CxTile(child: CxText('Nobody yet. When someone invites you, enter or scan their code here.')),
      for (var i = 0; i < list.length; i++) _PersonTile(f: list[i], first: i == 0, seen: ages[list[i].ownerId]),
      if (list.isNotEmpty) Center(child: Text('Nothing here uses the camera.', style: Cx.small)),
      CxButton('Enter or scan an invite code', outline: true, onTap: () => push(context, const ScanScreen())),
    ]);
  }
}

class _PersonTile extends StatelessWidget {
  const _PersonTile({required this.f, required this.first, required this.seen});
  final Following f;
  final bool first;
  final DateTime? seen;
  @override
  Widget build(BuildContext context) {
    final sub = !f.location ? 'Has not shared location with you' : (seen == null ? 'Looking for their location' : 'Last seen ${ago(seen!)}');
    Widget btn(String label, IconData? icon, VoidCallback? onTap, {bool outline = false, bool off = false}) => Expanded(
          child: Semantics(
            button: true,
            enabled: onTap != null,
            label: off ? '$label, not shared' : label,
            excludeSemantics: true,
            onTap: onTap,
            child: CxPress(
              onTap: onTap,
              scale: .95,
              child: Container(
                constraints: const BoxConstraints(minHeight: 48),
                padding: const EdgeInsets.symmetric(horizontal: Cx.s2, vertical: Cx.s2),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                    color: outline || off ? Colors.transparent : Cx.accent,
                    borderRadius: BorderRadius.circular(24),
                    border: outline ? Border.all(color: Cx.outlineC, width: 1.5) : (off ? Border.all(color: Cx.outlineC, width: 1.5) : null)),
                child: Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                  if (icon != null) ...[Icon(icon, size: 18, color: outline ? Cx.text : Cx.ground), const SizedBox(width: 8)],
                  Flexible(child: Text(label, textAlign: TextAlign.center, style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 15, fontWeight: FontWeight.w700, color: off ? Cx.faintC : (outline ? Cx.text : Cx.ground)))),
                ]),
              ),
            ),
          ),
        );
    return CxTile(
        child: Column(children: [
      Row(children: [
        CxAvatar(f.ownerEmail, yellow: first, size: Cx.sz(52), fontSize: Cx.sz(17)),
        const SizedBox(width: Cx.s3),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(f.ownerEmail, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 18, fontWeight: FontWeight.w700, color: Cx.text)),
            const SizedBox(height: 3),
            CxSwitcher(child: Text(sub, key: ValueKey(sub), style: Cx.small.copyWith(fontSize: 14))),
          ]),
        ),
      ]),
      const SizedBox(height: Cx.s3),
      IntrinsicHeight(child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        f.location ? btn('Where', Icons.place_outlined, () => push(context, WhereTheyAreScreen(person: f))) : btn('Where · not shared', null, null, off: true),
        const SizedBox(width: Cx.pair),
        btn(f.call ? 'Call' : 'Call · not allowed', f.call ? Icons.call_outlined : null, f.call ? () => push(context, CallScreen(name: f.ownerEmail, toAccountId: f.ownerId)) : null, outline: f.call, off: !f.call),
      ])),
    ]));
  }
}

class WhereTheyAreScreen extends StatefulWidget {
  const WhereTheyAreScreen({super.key, required this.person});
  final Following person;
  @override
  State<WhereTheyAreScreen> createState() => _WhereTheyAreScreenState();
}

class _WhereTheyAreScreenState extends State<WhereTheyAreScreen> with Ticker<WhereTheyAreScreen> {
  final map = MapController();
  final _card = GlobalKey();
  Point? p;
  Place? address;
  String? msg;
  bool loading = true;
  bool follow = true;

  @override
  void initState() {
    super.initState();
    // Their position is re-read every 20 seconds while this screen is open.
    WidgetsBinding.instance.addPostFrameCallback((_) => tickEvery(const Duration(seconds: 20), _load));
  }

  @override
  void dispose() {
    map.dispose();
    super.dispose();
  }

  double get _cardH => _card.currentContext?.size?.height ?? 0;

  Future<void> _load() async {
    if (!mounted) return;
    final s = SessionScope.of(context);
    setState(() {
      loading = true;
      msg = null;
    });
    try {
      final got = await s.api.locationOf(s.token!, widget.person.ownerId);
      if (!mounted) return;
      final moved = p == null || metresBetween(p!.lat, p!.lon, got.lat, got.lon) > 30;
      setState(() => p = got);
      if (follow) centreOn(map, got, cardHeight: _cardH);
      if (moved) {
        try {
          final a = await s.services.places.addressAt(got);
          if (mounted) setState(() => address = a);
        } on Exception {
          // the coordinates stay on screen
        }
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => msg = e.code == 'not_allowed' ? 'They have not shared their location with you.' : e.code == 'not_found' ? 'No location yet. It appears when they share it.' : e.message);
    } on Exception {
      if (mounted) setState(() => msg = 'Could not reach Cortex. Check the internet.');
    }
    if (mounted) setState(() => loading = false);
  }

  @override
  Widget build(BuildContext context) {
    final s = SessionScope.of(context);
    final pt = p;
    final stale = pt != null && DateTime.now().difference(pt.at).inMinutes > 30;
    final name = widget.person.ownerEmail;
    final big = pt == null ? (loading ? 'Looking' : 'No location') : (address?.name ?? '${pt.lat.toStringAsFixed(4)}, ${pt.lon.toStringAsFixed(4)}');
    return Scaffold(
      body: Stack(children: [
        Positioned.fill(
          child: Semantics(
            label: pt == null ? 'Map. Their position is not known yet' : 'Map showing where $name is',
            image: true,
            child: CxLiveMap(controller: map, me: pt, who: initials(name), onMoved: () {
              if (follow) setState(() => follow = false);
            }),
          ),
        ),
        Positioned(
          top: math.max(MediaQuery.paddingOf(context).top, 20.0) + Cx.s2,
          left: Cx.margin,
          right: Cx.margin,
          child: Row(children: [
            const CxBack(),
            const Spacer(),
            CxRound(
              label: follow ? 'Following them on the map' : 'Back to their position',
              toggled: follow,
              fill: follow ? Cx.accent : Cx.surface,
              onTap: () {
                setState(() => follow = true);
                if (pt != null) centreOn(map, pt, cardHeight: _cardH, zoom: 17);
              },
              child: Icon(follow ? Icons.my_location : Icons.location_searching, size: 20, color: follow ? Cx.ground : Cx.text),
            ),
          ]),
        ),
        Positioned(right: Cx.margin, top: math.max(MediaQuery.paddingOf(context).top, 20.0) + Cx.s2 + 44 + Cx.s2, child: const MapCredit()),
        Positioned(
          left: Cx.s2,
          right: Cx.s2,
          bottom: Cx.s2 + MediaQuery.paddingOf(context).bottom,
          child: CxSheetCard(
            key: _card,
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(color: Cx.surface, borderRadius: BorderRadius.circular(32), border: Border.all(color: Cx.lineC)),
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [
                CxAvatar(name, yellow: true, size: Cx.sz(52), fontSize: Cx.sz(17)),
                const SizedBox(width: Cx.s3),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(name.toUpperCase(), maxLines: 1, overflow: TextOverflow.ellipsis, style: Cx.label),
                    const SizedBox(height: 6),
                    CxSwitcher(
                      child: Text(big.toUpperCase(),
                          key: ValueKey(big), maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(fontFamily: 'Anton', fontSize: Cx.sz(26), height: 1.05, letterSpacing: .84, color: Cx.text)),
                    ),
                  ]),
                ),
              ]),
              const SizedBox(height: Cx.s3),
              Semantics(
                liveRegion: true,
                child: Text(
                    pt == null
                        ? (msg ?? 'Looking for their location.')
                        : '${address != null && address!.detail.isNotEmpty ? '${address!.detail}. ' : ''}Updated ${ago(pt.at)}, accurate to ${pt.accuracy.round()} m.${stale ? ' This may be out of date.' : ''} Checks again every 20 seconds.',
                    style: Cx.body.copyWith(fontSize: 14, color: stale ? Cx.danger : Cx.mutedC)),
              ),
              const SizedBox(height: Cx.s3),
              Row(children: [
                Expanded(child: CxButton(widget.person.call ? 'Call' : 'Calls off', icon: Icons.call_outlined, small: true, onTap: widget.person.call ? () => push(context, CallScreen(name: name, toAccountId: widget.person.ownerId)) : null)),
                const SizedBox(width: Cx.pair),
                Expanded(
                    child: CxButton('Go to them',
                        outline: true,
                        small: true,
                        icon: Icons.directions_walk,
                        onTap: pt == null ? null : () => s.services.opener.open(Uri.parse('https://www.google.com/maps/dir/?api=1&destination=${pt.lat},${pt.lon}&travelmode=walking')))),
              ]),
              const SizedBox(height: Cx.pair),
              CxButton('Refresh now', outline: true, small: true, busy: loading, onTap: _load),
            ]),
          ),
        ),
      ]),
    );
  }
}
