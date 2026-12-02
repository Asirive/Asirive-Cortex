import 'package:flutter/cupertino.dart' show CupertinoPageTransitionsBuilder;
import 'package:flutter/material.dart';

import 'motion.dart';

/// Colours and type from docs/architecture/APP-PLAN.md section 10.
class Cx {
  static const ground = Color(0xFF0A0A08);
  static const surface = Color(0xFF131A14);
  static const line = Color(0xFF223024);
  static const outline = Color(0xFF5C6F5F);
  static const text = Color(0xFFF4F4EC);
  static const muted = Color(0xFFB6BFB0);
  static const faint = Color(0xFF9AA394);
  // "Extra contrast" colours: brighter text and stronger outlines. [high] is set from Prefs.
  static bool high = false;
  static Color get mutedC => high ? const Color(0xFFE2E8DC) : muted;
  static Color get faintC => high ? const Color(0xFFCDD5C6) : faint;
  static Color get outlineC => high ? const Color(0xFF9DB1A0) : outline;
  static Color get lineC => high ? const Color(0xFF5C6F5F) : line;
  static const accent = Color(0xFFEAFF00);
  static const danger = Color(0xFFFF8A7D);

  // ---- Size and spacing -------------------------------------------------------------------------------------
  // The mockups are drawn at 390 wide. [w] is the usable width (screen width, capped at [maxContent]) and [k] is
  // how much bigger or smaller than the mockup this phone is, clamped so nothing gets silly on a 320dp phone or a
  // tablet. Both are set in main.dart from the real screen size before anything builds.
  static double w = 390;
  static double k = 1;
  static const maxContent = 560.0;

  static void measure(double screenWidth) {
    w = screenWidth.clamp(280.0, maxContent);
    k = (w / 390).clamp(0.84, 1.12);
  }

  /// Side gutter: tighter on very small phones, roomier on big ones.
  static double get margin => w < 350 ? 12 : (w >= 480 ? 20 : 16);

  /// Scales a mockup size to this phone.
  static double sz(double v) => v * k;

  // One spacing scale (4-point) for the whole app.
  static const s1 = 4.0, s2 = 8.0, s3 = 12.0, s4 = 16.0, s5 = 24.0, s6 = 32.0;

  /// Between blocks on a screen.
  static const gap = s4;

  /// Between siblings that belong together: tiles side by side, stacked buttons.
  static const pair = s3;

  /// Inside tiles and cards.
  static const pad = EdgeInsets.symmetric(horizontal: s4, vertical: 14);

  static const tileRadius = 22.0;

  static const display = TextStyle(
      fontFamily: 'Anton', fontSize: 44, height: 1, color: accent, letterSpacing: 1.3);
  static const chipFill = Color(0xFF26342A);
  static const dangerLine = Color(0xFF5A2F2A);
  static TextStyle get body => TextStyle(
      fontFamily: 'SpaceGrotesk', fontSize: 15, height: 1.45, color: mutedC);
  static TextStyle get small => TextStyle(
      fontFamily: 'SpaceGrotesk', fontSize: 13, height: 1.35, color: faintC);
  static const strong = TextStyle(
      fontFamily: 'SpaceGrotesk', fontSize: 17, fontWeight: FontWeight.w700, color: text);
  static TextStyle get label => TextStyle(
      fontFamily: 'JetBrainsMono', fontSize: 12, letterSpacing: 1.7, color: faintC);

  static ThemeData theme() => ThemeData(
        brightness: Brightness.dark,
        scaffoldBackgroundColor: ground,
        canvasColor: ground,
        colorScheme: const ColorScheme.dark(
            primary: accent, onPrimary: ground, surface: surface, error: danger),
        fontFamily: 'SpaceGrotesk',
        useMaterial3: true,
        splashFactory: NoSplash.splashFactory, // presses are shown by CxPress, not ink
        highlightColor: Colors.transparent,
        pageTransitionsTheme: const PageTransitionsTheme(builders: {
          TargetPlatform.android: CxPageTransitions(),
          TargetPlatform.iOS: CupertinoPageTransitionsBuilder(), // keeps swipe-from-the-edge to go back
          TargetPlatform.linux: CxPageTransitions(),
          TargetPlatform.macOS: CupertinoPageTransitionsBuilder(),
          TargetPlatform.windows: CxPageTransitions(),
          TargetPlatform.fuchsia: CxPageTransitions(),
        }),
        textSelectionTheme: TextSelectionThemeData(
            cursorColor: accent, selectionColor: accent.withValues(alpha: .35), selectionHandleColor: accent),
        progressIndicatorTheme: const ProgressIndicatorThemeData(color: accent, refreshBackgroundColor: surface),
        snackBarTheme: SnackBarThemeData(
          behavior: SnackBarBehavior.floating,
          backgroundColor: surface,
          elevation: 0,
          insetPadding: const EdgeInsets.fromLTRB(s4, 0, s4, s4),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(tileRadius), side: const BorderSide(color: line)),
          contentTextStyle: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 15, fontWeight: FontWeight.w600, color: text),
          actionTextColor: accent,
        ),
        bottomSheetTheme: const BottomSheetThemeData(backgroundColor: Colors.transparent, elevation: 0),
      );
}
