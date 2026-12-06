import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';

import '../api.dart';
import '../map.dart';
import '../scope.dart';
import '../services.dart';
import '../session.dart';
import '../shell_nav.dart';
import '../theme.dart';
import '../ui.dart';
import '../widgets.dart';
import 'people.dart';
import 'settings.dart';

/// "Where I am": a live map of the owner's position. While it is open the position follows the GPS, and if
/// anyone is allowed to see it, it is shared (first fix, then every 30 seconds or 25 metres). Search finds a
/// place, says how far and which way, and hands walking directions to the phone's maps app.
class MyMapScreen extends StatefulWidget {
  const MyMapScreen({super.key, this.search = false});

  /// Opened from "Find a place": the search field is focused straight away.
  final bool search;
  @override
  State<MyMapScreen> createState() => _MyMapScreenState();
}

class _MyMapScreenState extends State<MyMapScreen> {
  final map = MapController();
  final query = TextEditingController();
  final focus = FocusNode();
  final _card = GlobalKey();
  StreamSubscription<Point>? _sub;

  Point? p;
  LocationOff? off;
  bool follow = true;
  Place? address;
  Point? _addressFor;

  Point? _shared;
  DateTime? _sharedAt;
  String? shareNote;

  List<Place>? results;
  bool searching = false;
  String? searchNote;
  Place? dest;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _start();
      if (widget.search) focus.requestFocus();
    });
  }

  @override
  void dispose() {
    _sub?.cancel();
    query.dispose();
    focus.dispose();
    map.dispose();
    super.dispose();
  }

  double get _cardH => _card.currentContext?.size?.height ?? 0;

  void _start() {
    final s = SessionScope.of(context);
    _sub?.cancel();
    setState(() => off = null);
    _sub = s.services.location.watch().listen(_fix, onError: (Object e) {
      if (mounted) setState(() => off = e is LocationOff ? e : const LocationOff('Could not read your position. Try again.'));
    });
  }

  void _fix(Point got) {
    if (!mounted) return;
    final first = p == null;
    setState(() => p = got);
    if (follow && dest == null) centreOn(map, got, cardHeight: _cardH, zoom: first ? 17 : null);
    _share(got);
    _address(got);
  }

  List<Companion> _viewers() => SessionScope.of(context).links.owned.where((c) => c.state == 'active' && c.location).toList();

  /// Uploads only when someone can see it, and not more than every 30 s / 25 m.
  Future<void> _share(Point got, {bool force = false}) async {
    if (_viewers().isEmpty) return;
    final last = _shared, at = _sharedAt;
    if (!force && last != null && at != null && DateTime.now().difference(at).inSeconds < 30 && metresBetween(last.lat, last.lon, got.lat, got.lon) < 25) return;
    _shared = got;
    _sharedAt = DateTime.now();
    final s = SessionScope.of(context);
    try {
      await s.api.putLocation(s.token!, got.lat, got.lon, got.accuracy);
      if (mounted && shareNote != null) setState(() => shareNote = null);
    } on Exception catch (e) {
      _sharedAt = null; // try again on the next fix
      if (mounted) setState(() => shareNote = e is ApiException ? e.message : 'Could not share your position. It will retry.');
    }
  }

  /// Street address for the card and for "Say where I am"; refreshed after 40 m.
  Future<void> _address(Point got) async {
    final last = _addressFor;
    if (last != null && metresBetween(last.lat, last.lon, got.lat, got.lon) < 40) return;
    _addressFor = got;
    try {
      final a = await SessionScope.of(context).services.places.addressAt(got);
      if (mounted) setState(() => address = a);
    } on Exception {
      _addressFor = null;
    }
  }

  Future<void> _search() async {
    final q = query.text.trim();
    if (q.isEmpty) return;
    focus.unfocus();
    setState(() {
      searching = true;
      searchNote = null;
    });
    try {
      final r = await SessionScope.of(context).services.places.search(q, near: p);
      if (!mounted) return;
      setState(() {
        results = r;
        searchNote = r.isEmpty ? 'Nothing found for "$q". Try another name or add the area.' : null;
      });
    } on Exception catch (e) {
      if (mounted) setState(() => searchNote = e is ApiException ? e.message : 'Search did not work. Check the internet and try again.');
    }
    if (mounted) setState(() => searching = false);
  }

  void _pick(Place pl) {
    setState(() {
      dest = pl;
      results = null;
      follow = false;
    });
    final me = p;
    if (me == null) {
      centreOn(map, Point(pl.lat, pl.lon, 0, DateTime.now()), cardHeight: _cardH, zoom: 16);
    } else {
      try {
        map.fitCamera(CameraFit.coordinates(
          coordinates: [ll(me), ll(Point(pl.lat, pl.lon, 0, DateTime.now()))],
          padding: EdgeInsets.fromLTRB(56, 150, 56, _cardH + 56),
          maxZoom: 17,
        ));
      } on Object {
        // not laid out yet
      }
    }
    SessionScope.of(context).services.speaker.say(_howFar(pl));
  }

  String _howFar(Place pl) {
    final me = p;
    if (me == null) return '${pl.name}. Your own position is not found yet.';
    final m = metresBetween(me.lat, me.lon, pl.lat, pl.lon);
    return '${pl.name} is about ${distanceWords(m)} to the ${directionWord(me.lat, me.lon, pl.lat, pl.lon)}.';
  }

  String _whereSpoken() {
    final me = p;
    if (me == null) return off?.message ?? 'Still finding your position. Hold the phone still for a moment.';
    final near = address == null ? 'Your position is found' : 'You are near ${address!.name}${address!.detail.isEmpty ? '' : ', ${address!.detail.split(', ').first}'}';
    final n = _viewers().length;
    return '$near, accurate to about ${me.accuracy.round()} metres. ${n == 0 ? 'Nobody can see it.' : '$n ${n == 1 ? 'person can' : 'people can'} see it.'}';
  }

  void _recentre() {
    final me = p;
    setState(() {
      follow = true;
      dest = null;
    });
    if (me != null) centreOn(map, me, cardHeight: _cardH, zoom: 17);
  }

  @override
  Widget build(BuildContext context) {
    final s = SessionScope.of(context);
    final top = math.max(MediaQuery.paddingOf(context).top, 20.0) + Cx.s2;
    return Scaffold(
      resizeToAvoidBottomInset: false,
      body: Stack(children: [
        Positioned.fill(
          child: Semantics(
            label: p == null ? 'Map. Your position is not found yet' : 'Map showing your position${dest == null ? '' : ' and ${dest!.name}'}',
            image: true,
            child: CxLiveMap(
              controller: map,
              me: p,
              place: dest,
              onMoved: () {
                if (follow) setState(() => follow = false);
              },
              onTap: () => focus.unfocus(),
            ),
          ),
        ),
        Positioned(right: Cx.margin, top: top + 48 + Cx.s2, child: const MapCredit()),
        // Back, search, re-centre.
        Positioned(
          top: top,
          left: Cx.margin,
          right: Cx.margin,
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              const CxBack(),
              const SizedBox(width: Cx.s2),
              Expanded(child: _SearchBar(controller: query, focus: focus, busy: searching, onSubmit: _search, onClear: () {
                query.clear();
                setState(() {
                  results = null;
                  searchNote = null;
                });
              })),
              const SizedBox(width: Cx.s2),
              CxRound(
                label: follow ? 'Following your position' : 'Back to my position',
                toggled: follow,
                fill: follow ? Cx.accent : Cx.surface,
                onTap: _recentre,
                child: Icon(follow ? Icons.my_location : Icons.location_searching, size: 20, color: follow ? Cx.ground : Cx.text),
              ),
            ]),
            if (results != null || searchNote != null)
              CxAppear(
                child: Padding(
                  padding: const EdgeInsets.only(top: Cx.s2),
                  child: _Results(results: results ?? const [], note: searchNote, from: p, onPick: _pick),
                ),
              ),
          ]),
        ),
        Positioned(
          left: Cx.s2,
          right: Cx.s2,
          bottom: Cx.s2 + MediaQuery.paddingOf(context).bottom,
          child: CxSheetCard(
            key: _card,
            padding: const EdgeInsets.fromLTRB(20, 18, 20, 20),
            decoration: BoxDecoration(color: Cx.surface, borderRadius: BorderRadius.circular(32), border: Border.all(color: Cx.lineC)),
            child: ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * .55),
              child: SingleChildScrollView(
                child: AnimatedSize(
                  duration: Mo.of(context, Mo.base),
                  curve: Mo.emphasized,
                  alignment: Alignment.topCenter,
                  child: CxSwitcher(child: KeyedSubtree(key: ValueKey(dest == null ? 'me' : 'dest'), child: dest == null ? _meCard(s) : _destCard(s))),
                ),
              ),
            ),
          ),
        ),
      ]),
    );
  }

  Widget _big(String text) => Semantics(
        liveRegion: true,
        child: CxSwitcher(
          child: Text(text.toUpperCase(),
              key: ValueKey(text), maxLines: 2, overflow: TextOverflow.ellipsis, style: TextStyle(fontFamily: 'Anton', fontSize: Cx.sz(28), height: 1.05, letterSpacing: .84, color: Cx.text)),
        ),
      );

  Widget _meCard(Session s) {
    final viewers = _viewers();
    final me = p;
    final label = off != null ? 'YOU · LOCATION OFF' : (me == null ? 'YOU · FINDING YOU' : (viewers.isEmpty ? 'YOU · LIVE' : 'YOU · LIVE · SHARED'));
    final big = me == null ? 'Where I am' : (address?.name ?? '${me.lat.toStringAsFixed(4)}, ${me.lon.toStringAsFixed(4)}');
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        if (me != null && off == null) ...[
          CxPulse(color: Cx.accent, spread: 6, rings: 1, child: Container(width: 8, height: 8, decoration: const BoxDecoration(color: Cx.accent, shape: BoxShape.circle))),
          const SizedBox(width: Cx.s2),
        ],
        Expanded(child: Text(label, style: Cx.label)),
      ]),
      const SizedBox(height: 6),
      _big(big),
      if (me != null) ...[
        const SizedBox(height: 6),
        Text(
            '${address != null && address!.detail.isNotEmpty ? '${address!.detail} · ' : ''}accurate to ${me.accuracy.round()} m',
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: Cx.small),
      ],
      const SizedBox(height: Cx.s3),
      _ViewersRow(viewers: viewers),
      if (off != null) ...[const SizedBox(height: Cx.s3), CxNotice(off!.message, error: true)],
      if (shareNote != null) ...[const SizedBox(height: Cx.s3), CxNotice(shareNote!, error: true)],
      const SizedBox(height: Cx.s3),
      if (off != null)
        CxButton(off!.settings ? 'Open phone settings' : 'Try again', icon: Icons.near_me_outlined, onTap: off!.settings ? () => s.services.location.openSettings() : _start)
      else
        CxButton('Say where I am', icon: Icons.volume_up_outlined, onTap: () => s.services.speaker.say(_whereSpoken())),
      if (off != null && off!.settings) ...[const SizedBox(height: Cx.pair), CxButton('Try again', outline: true, onTap: _start)],
      const SizedBox(height: Cx.pair),
      Row(children: [
        Expanded(child: CxButton('Open in Maps', outline: true, small: true, onTap: me == null ? null : () => s.services.opener.open(Uri.parse('https://maps.google.com/?q=${me.lat},${me.lon}')))),
        const SizedBox(width: Cx.pair),
        Expanded(child: CxButton('Clear history', outline: true, small: true, onTap: () => push(context, const PrivacyScreen(owner: true)))),
      ]),
    ]);
  }

  Widget _destCard(Session s) {
    final d = dest!;
    final me = p;
    final m = me == null ? null : metresBetween(me.lat, me.lon, d.lat, d.lon);
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [
        Expanded(child: Text(m == null ? 'PLACE' : 'PLACE · ${distanceShort(m).toUpperCase()} ${directionWord(me!.lat, me.lon, d.lat, d.lon).toUpperCase()}', style: Cx.label)),
        CxPress(
          onTap: () => setState(() => dest = null),
          child: Semantics(
            button: true,
            label: 'Close place',
            excludeSemantics: true,
            child: SizedBox(width: 48, height: 48, child: Align(alignment: Alignment.centerRight, child: Icon(Icons.close, size: 20, color: Cx.faintC))),
          ),
        ),
      ]),
      const SizedBox(height: 2),
      _big(d.name),
      if (d.detail.isNotEmpty) ...[const SizedBox(height: 6), Text(d.detail, maxLines: 2, overflow: TextOverflow.ellipsis, style: Cx.small)],
      const SizedBox(height: Cx.s4),
      CxButton('Walk there',
          icon: Icons.directions_walk,
          onTap: () => s.services.opener.open(Uri.parse('https://www.google.com/maps/dir/?api=1&destination=${d.lat},${d.lon}&travelmode=walking'))),
      const SizedBox(height: Cx.pair),
      Row(children: [
        Expanded(child: CxButton('Say how far', outline: true, small: true, onTap: () => s.services.speaker.say(_howFar(d)))),
        const SizedBox(width: Cx.pair),
        Expanded(child: CxButton('Back to me', outline: true, small: true, onTap: _recentre)),
      ]),
    ]);
  }
}

class _SearchBar extends StatelessWidget {
  const _SearchBar({required this.controller, required this.focus, required this.busy, required this.onSubmit, required this.onClear});
  final TextEditingController controller;
  final FocusNode focus;
  final bool busy;
  final VoidCallback onSubmit, onClear;
  @override
  Widget build(BuildContext context) => Container(
        height: 48,
        padding: const EdgeInsets.only(left: Cx.s4, right: Cx.s1),
        decoration: BoxDecoration(color: Cx.surface, borderRadius: BorderRadius.circular(24), border: Border.all(color: Cx.outlineC)),
        child: Row(children: [
          Icon(Icons.search, size: 20, color: Cx.faintC),
          const SizedBox(width: Cx.s2),
          Expanded(
            child: TextField(
              controller: controller,
              focusNode: focus,
              textInputAction: TextInputAction.search,
              onSubmitted: (_) => onSubmit(),
              style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 16, color: Cx.text),
              decoration: InputDecoration(
                isCollapsed: true,
                border: InputBorder.none,
                hintText: 'Find a place',
                hintStyle: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 16, color: Cx.faintC),
                semanticCounterText: '',
              ),
            ),
          ),
          SizedBox(
            width: 40,
            height: 40,
            child: busy
                ? const Padding(padding: EdgeInsets.all(11), child: CircularProgressIndicator(strokeWidth: 2))
                : ListenableBuilder(
                    listenable: controller,
                    builder: (context, _) => controller.text.isEmpty
                        ? const SizedBox()
                        : Semantics(button: true, label: 'Clear search', excludeSemantics: true, onTap: onClear, child: CxPress(onTap: onClear, child: SizedBox(width: 48, height: 48, child: Icon(Icons.close, size: 18, color: Cx.faintC)))),
                  ),
          ),
        ]),
      );
}

class _Results extends StatelessWidget {
  const _Results({required this.results, required this.note, required this.from, required this.onPick});
  final List<Place> results;
  final String? note;
  final Point? from;
  final ValueChanged<Place> onPick;
  @override
  Widget build(BuildContext context) => Container(
        constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * .4),
        decoration: BoxDecoration(color: Cx.surface, borderRadius: BorderRadius.circular(Cx.tileRadius), border: Border.all(color: Cx.lineC)),
        child: note != null
            ? Padding(padding: Cx.pad, child: CxNotice(note!))
            : ListView.separated(
                padding: const EdgeInsets.symmetric(vertical: Cx.s1),
                shrinkWrap: true,
                itemCount: results.length,
                separatorBuilder: (_, _) => Divider(height: 1, color: Cx.lineC, indent: Cx.s4, endIndent: Cx.s4),
                itemBuilder: (context, i) {
                  final r = results[i];
                  final f = from;
                  final m = f == null ? null : metresBetween(f.lat, f.lon, r.lat, r.lon);
                  return Semantics(
                    button: true,
                    label: '${r.name}. ${r.detail}${m == null ? '' : '. ${distanceWords(m)} away'}',
                    excludeSemantics: true,
                    onTap: () => onPick(r),
                    child: CxPress(
                      onTap: () => onPick(r),
                      scale: .98,
                      child: Container(
                        color: Colors.transparent,
                        constraints: const BoxConstraints(minHeight: 56),
                        padding: Cx.pad,
                        child: Row(children: [
                          Icon(Icons.place_outlined, size: 20, color: Cx.accent),
                          const SizedBox(width: Cx.s3),
                          Expanded(
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              Text(r.name, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 16, fontWeight: FontWeight.w600, color: Cx.text)),
                              if (r.detail.isNotEmpty) Text(r.detail, maxLines: 1, overflow: TextOverflow.ellipsis, style: Cx.small),
                            ]),
                          ),
                          if (m != null) ...[const SizedBox(width: Cx.s2), Text(distanceShort(m), style: Cx.label)],
                        ]),
                      ),
                    ),
                  );
                },
              ),
      );
}

/// Who can see the owner's position, with a way to change it.
class _ViewersRow extends StatelessWidget {
  const _ViewersRow({required this.viewers});
  final List<Companion> viewers;
  @override
  Widget build(BuildContext context) {
    final n = math.min(viewers.length, 3);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(color: Cx.ground, borderRadius: BorderRadius.circular(22)),
      child: Row(children: [
        if (n > 0) ...[
          SizedBox(
            width: 34.0 + (n - 1) * 24,
            height: 34,
            child: Stack(children: [
              for (var i = 0; i < n; i++)
                Positioned(
                  left: i * 24.0,
                  child: Container(
                    width: 34,
                    height: 34,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(shape: BoxShape.circle, color: i == 0 ? Cx.accent : const Color(0xFF34463A), border: Border.all(color: Cx.ground, width: 2)),
                    child: Text(initials(viewers[i].label), style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 12, fontWeight: FontWeight.w700, color: i == 0 ? Cx.ground : Cx.text)),
                  ),
                ),
            ]),
          ),
          const SizedBox(width: Cx.s3),
        ],
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(viewers.isEmpty ? 'Only you can see this' : '${viewers.length} ${viewers.length == 1 ? 'person sees' : 'people see'} it live',
                style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 15, fontWeight: FontWeight.w600, color: Cx.text)),
            Text(viewers.isEmpty ? 'Nothing is sent while nobody is allowed' : viewers.map((c) => c.label).join(', '), maxLines: 1, overflow: TextOverflow.ellipsis, style: Cx.small),
          ]),
        ),
        Semantics(
          button: true,
          label: 'Manage who can see my location',
          excludeSemantics: true,
          onTap: () => ShellNav.go(AppTab.people, context),
          child: CxPress(
              onTap: () => ShellNav.go(AppTab.people, context),
              child: const SizedBox(height: 48, child: Center(child: Text('Manage', style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 14, fontWeight: FontWeight.w600, color: Cx.accent))))),
        ),
      ]),
    );
  }
}
