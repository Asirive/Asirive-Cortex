import 'dart:convert';
import 'dart:math' as math;

import 'package:http/http.dart' as http;

import 'api.dart';

/// A named place from search, or the address of a position.
class Place {
  const Place(this.name, this.detail, this.lat, this.lon);
  final String name;

  /// The rest of the address, for telling two "Bus stop"s apart.
  final String detail;
  final double lat, lon;

  factory Place.fromNominatim(Map<String, dynamic> j) {
    final full = (j['display_name'] as String? ?? '').split(', ');
    final own = (j['name'] as String?)?.trim() ?? '';
    final name = own.isNotEmpty ? own : (full.isEmpty ? 'Unnamed place' : full.take(2).join(', '));
    final rest = full.where((p) => p != own).take(3).join(', ');
    return Place(name, rest, double.parse('${j['lat']}'), double.parse('${j['lon']}'));
  }
}

/// Place search and street addresses. Only what the person types, or the position they ask about, is sent.
abstract class Places {
  /// Up to six matches for [query], nearest to [near] first when given.
  Future<List<Place>> search(String query, {Point? near});

  /// The street address at [p], or null when it cannot be found.
  Future<Place?> addressAt(Point p);
}

/// OpenStreetMap's Nominatim. Its rules: at most one request a second and a real app name, so the app only
/// searches when the person presses search, never while they type.
class NominatimPlaces implements Places {
  NominatimPlaces({http.Client? client}) : _c = client ?? http.Client();
  final http.Client _c;
  static const _host = 'nominatim.openstreetmap.org';
  static const _headers = {'User-Agent': 'AsiriveCortex/0.1 (com.asirive.cortex_app)', 'Accept-Language': 'en'};

  Future<dynamic> _get(String path, Map<String, String> q) async {
    final r = await _c.get(Uri.https(_host, path, {...q, 'format': 'jsonv2'}), headers: _headers).timeout(const Duration(seconds: 10));
    if (r.statusCode != 200) throw ApiException(r.statusCode, 'places_failed', 'Place search is not answering. Try again in a moment.');
    return jsonDecode(utf8.decode(r.bodyBytes));
  }

  @override
  Future<List<Place>> search(String query, {Point? near}) async {
    final q = {'q': query.trim(), 'limit': '6'};
    if (near != null) {
      // Prefer results around the person without ruling out the rest.
      q['viewbox'] = '${near.lon - .15},${near.lat + .15},${near.lon + .15},${near.lat - .15}';
    }
    final list = (await _get('/search', q) as List).cast<Map<String, dynamic>>().map(Place.fromNominatim).toList();
    if (near != null) list.sort((a, b) => metresBetween(near.lat, near.lon, a.lat, a.lon).compareTo(metresBetween(near.lat, near.lon, b.lat, b.lon)));
    return list;
  }

  @override
  Future<Place?> addressAt(Point p) async {
    final j = await _get('/reverse', {'lat': '${p.lat}', 'lon': '${p.lon}', 'zoom': '18'});
    if (j is! Map<String, dynamic> || j['lat'] == null) return null;
    return Place.fromNominatim(j);
  }
}

/// Great-circle distance in metres.
double metresBetween(double lat1, double lon1, double lat2, double lon2) {
  const r = 6371000.0;
  double rad(double d) => d * math.pi / 180;
  final dLat = rad(lat2 - lat1), dLon = rad(lon2 - lon1);
  final a = math.pow(math.sin(dLat / 2), 2) + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.pow(math.sin(dLon / 2), 2);
  return 2 * r * math.asin(math.sqrt(a));
}

/// "north-east" etc., from the first point towards the second.
String directionWord(double lat1, double lon1, double lat2, double lon2) {
  double rad(double d) => d * math.pi / 180;
  final y = math.sin(rad(lon2 - lon1)) * math.cos(rad(lat2));
  final x = math.cos(rad(lat1)) * math.sin(rad(lat2)) - math.sin(rad(lat1)) * math.cos(rad(lat2)) * math.cos(rad(lon2 - lon1));
  final deg = (math.atan2(y, x) * 180 / math.pi + 360) % 360;
  const words = ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'];
  return words[((deg + 22.5) % 360 ~/ 45)];
}

/// "350 metres" / "1.2 kilometres", the way it is said aloud.
String distanceWords(double m) => m < 950 ? '${(m / 10).round() * 10} metres' : '${(m / 1000).toStringAsFixed(1)} kilometres';

/// Short form for the screen: "350 m" / "1.2 km".
String distanceShort(double m) => m < 950 ? '${(m / 10).round() * 10} m' : '${(m / 1000).toStringAsFixed(1)} km';
