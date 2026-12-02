import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';

import 'api.dart';
import 'motion.dart';
import 'places.dart';
import 'theme.dart';

/// Where the map starts before any position is known.
const singapore = LatLng(1.3521, 103.8198);

LatLng ll(Point p) => LatLng(p.lat, p.lon);

/// A real street map in the app's colours: OpenStreetMap tiles darkened on the phone, the person as a pulsing yellow dot
/// inside a ring the size of the GPS accuracy, and an optional place pin.
///
/// Under tests no tiles are fetched (there is no network), so the map is just the dark ground.
class CxLiveMap extends StatelessWidget {
  const CxLiveMap({super.key, required this.controller, this.me, this.place, this.who, this.onMoved, this.onTap});
  final MapController controller;

  /// The person shown: the owner's own position, or the person a companion follows.
  final Point? me;

  /// Initials on the dot when it is someone else; null shows the plain "you" dot.
  final String? who;
  final Place? place;

  /// Called when the person drags the map, so the screen can stop following.
  final VoidCallback? onMoved;
  final VoidCallback? onTap;

  static bool tiles = Mo.ambient;

  @override
  Widget build(BuildContext context) {
    final p = me;
    final dot = who == null ? 22.0 : 44.0;
    return FlutterMap(
      mapController: controller,
      options: MapOptions(
        initialCenter: p == null ? singapore : ll(p),
        initialZoom: p == null ? 11 : 17,
        minZoom: 3,
        maxZoom: 19,
        backgroundColor: const Color(0xFF0F130F),
        interactionOptions: const InteractionOptions(flags: InteractiveFlag.all & ~InteractiveFlag.rotate),
        onPositionChanged: (_, byGesture) {
          if (byGesture) onMoved?.call();
        },
        onTap: onTap == null ? null : (_, _) => onTap!(),
      ),
      children: [
        if (tiles)
          TileLayer(
            // OpenStreetMap's own tiles need no key (CARTO's dark tiles now do). Darkened on the phone to match the app.
            urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
            maxNativeZoom: 19,
            userAgentPackageName: 'com.asirive.cortex_app',
            tileBuilder: darkModeTileBuilder,
          ),
        if (p != null)
          CircleLayer(circles: [
            CircleMarker(
              point: ll(p),
              radius: p.accuracy.clamp(5, 500),
              useRadiusInMeter: true,
              color: Cx.accent.withValues(alpha: .10),
              borderColor: Cx.accent.withValues(alpha: .45),
              borderStrokeWidth: 1.5,
            ),
          ]),
        MarkerLayer(markers: [
          if (place != null)
            Marker(
              point: LatLng(place!.lat, place!.lon),
              width: 44,
              height: 52,
              alignment: Alignment.topCenter,
              child: const _Pin(),
            ),
          if (p != null)
            Marker(
              point: ll(p),
              width: dot + 60,
              height: dot + 60,
              child: Center(
                child: CxPulse(
                  color: Cx.accent,
                  spread: 26,
                  child: Container(
                    width: dot,
                    height: dot,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(shape: BoxShape.circle, color: Cx.accent, border: Border.all(color: Cx.ground, width: who == null ? 4 : 3)),
                    child: who == null
                        ? null
                        : Text(who!, style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 14, fontWeight: FontWeight.w700, color: Cx.ground)),
                  ),
                ),
              ),
            ),
        ]),
      ],
    );
  }
}

class _Pin extends StatelessWidget {
  const _Pin();
  @override
  Widget build(BuildContext context) => TweenAnimationBuilder<double>(
        tween: Tween(begin: 0, end: 1),
        duration: Mo.reduced(context) ? Duration.zero : Mo.slow,
        curve: Curves.easeOutBack,
        builder: (context, t, child) => Transform.translate(offset: Offset(0, (1 - t) * -24), child: Opacity(opacity: t.clamp(0.0, 1.0), child: child)),
        child: Column(children: [
          Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(color: Cx.text, shape: BoxShape.circle, border: Border.all(color: Cx.ground, width: 3)),
            child: const Icon(Icons.flag, size: 18, color: Cx.ground),
          ),
          Container(width: 3, height: 14, color: Cx.text),
        ]),
      );
}

/// Map data credit. Required by OpenStreetMap; small, but always on screen.
class MapCredit extends StatelessWidget {
  const MapCredit({super.key});
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
          decoration: BoxDecoration(color: Cx.ground.withValues(alpha: .7), borderRadius: BorderRadius.circular(6)),
          child: const Text('© OpenStreetMap contributors', textScaler: TextScaler.noScaling, style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 10, color: Cx.faint)),
        ),
      );
}

/// Moves the camera to [p], keeping it in the visible strip above a bottom card [cardHeight] tall.
void centreOn(MapController c, Point p, {double cardHeight = 0, double? zoom}) {
  try {
    c.move(ll(p), zoom ?? (c.camera.zoom < 15 ? 17 : c.camera.zoom), offset: Offset(0, -cardHeight / 2));
  } on Object {
    // the map is not laid out yet; the first frame starts at the right place anyway
  }
}
