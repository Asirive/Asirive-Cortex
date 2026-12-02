import 'dart:io' show Platform;
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Motion tokens. One curve family for the whole app, so everything moves alike:
/// things arrive fast and settle softly (emphasized decelerate), and leave quicker than they came.
///
/// Rules (apps/AGENTS.md rule 4):
/// - Every animation ends on its own. The only loops show a live state (ringing, looking for a code, your live
///   position, a check running) and stop the moment that state ends; decorative loops play a few times and rest.
/// - The phone's "remove animations" setting turns all of it off: content is simply there, at once.
/// - Fading content stays readable by a screen reader; content on its way out is hidden from it.
class Mo {
  static const fast = Duration(milliseconds: 140);
  static const base = Duration(milliseconds: 260);
  static const slow = Duration(milliseconds: 420);
  static const page = Duration(milliseconds: 380);

  /// Between the items of a staggered list (Reveal, CxScreen).
  static const stagger = Duration(milliseconds: 40);

  static const emphasized = Cubic(0.2, 0.0, 0.0, 1.0);
  static const decelerate = Cubic(0.05, 0.7, 0.1, 1.0);
  static const accelerate = Cubic(0.3, 0.0, 0.8, 0.15);

  /// [d], or zero when the phone asked for no animations.
  static Duration of(BuildContext c, Duration d) => reduced(c) ? Duration.zero : d;

  /// Looping motion (pulses, the safety wave, the ringing halo). Off under `flutter test`, where an endless
  /// animation would never let the test settle.
  static bool ambient = !_underTest;
  static final bool _underTest = () {
    try {
      return Platform.environment.containsKey('FLUTTER_TEST');
    } on Object {
      return false;
    }
  }();

  /// The phone asked for less motion (Android "Remove animations", iOS "Reduce motion").
  static bool reduced(BuildContext c) => MediaQuery.maybeDisableAnimationsOf(c) ?? false;

  /// Should looping motion run here?
  static bool loops(BuildContext c) => ambient && !reduced(c);
}

/// Page transition for every route: a short shared-axis move. The new page slides in 32px from the right
/// and fades up; the page underneath slides 32px left and fades out. Back runs the same in reverse.
/// With reduced motion it is a plain cross-fade.
class CxPageTransitions extends PageTransitionsBuilder {
  const CxPageTransitions();

  @override
  Duration get transitionDuration => Mo.page;

  @override
  Widget buildTransitions<T>(PageRoute<T> route, BuildContext context, Animation<double> animation,
      Animation<double> secondaryAnimation, Widget child) {
    if (Mo.reduced(context)) return FadeTransition(opacity: animation, child: child);
    return _SharedAxis(animation: animation, secondary: secondaryAnimation, child: child);
  }
}

class _SharedAxis extends StatelessWidget {
  const _SharedAxis({required this.animation, required this.secondary, required this.child});
  final Animation<double> animation, secondary;
  final Widget child;
  static const _shift = 32.0;

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: Listenable.merge([animation, secondary]),
        child: RepaintBoundary(child: child),
        builder: (context, child) {
          final forward = animation.status != AnimationStatus.reverse;
          final a = (forward ? Mo.emphasized : Mo.emphasized.flipped).transform(animation.value);
          final s = Mo.emphasized.transform(secondary.value);
          final inOpacity = const Interval(0.2, 1).transform(animation.value);
          final outOpacity = 1 - const Interval(0, 0.45).transform(secondary.value);
          return Opacity(
            opacity: (inOpacity * outOpacity).clamp(0.0, 1.0),
            child: Transform.translate(offset: Offset((1 - a) * _shift - s * _shift, 0), child: child),
          );
        },
      );
}

/// Press feedback for anything tappable: shrinks a little under the finger and springs back, with a light
/// haptic tick on tap. Disabled (no [onTap]) means no movement and no haptic.
class CxPress extends StatefulWidget {
  const CxPress({super.key, required this.child, this.onTap, this.scale = 0.96, this.haptic = true, this.onLongPress});
  final Widget child;
  final VoidCallback? onTap;
  final VoidCallback? onLongPress;
  final double scale;
  final bool haptic;
  @override
  State<CxPress> createState() => _CxPressState();
}

class _CxPressState extends State<CxPress> with SingleTickerProviderStateMixin {
  late final _c = AnimationController(vsync: this, duration: Mo.fast, reverseDuration: Mo.base);
  late final _s = Tween<double>(begin: 1, end: widget.scale).animate(CurvedAnimation(parent: _c, curve: Mo.emphasized));

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  void _release() {
    if (!mounted) return;
    // a quick tap never held the press long enough to show it: finish the dip, then spring back
    if (_c.value < 1 && _c.status == AnimationStatus.forward) {
      _c.forward().whenComplete(() => mounted ? _c.reverse() : null);
    } else {
      _c.reverse();
    }
  }

  @override
  Widget build(BuildContext context) {
    final on = widget.onTap != null;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapDown: on ? (_) => Mo.reduced(context) ? null : _c.forward() : null,
      onTapUp: on ? (_) => _release() : null,
      onTapCancel: on ? () => _c.reverse() : null,
      onLongPress: widget.onLongPress,
      onTap: on
          ? () {
              if (widget.haptic) HapticFeedback.selectionClick();
              widget.onTap!();
            }
          : null,
      child: ScaleTransition(scale: _s, child: widget.child),
    );
  }
}

/// Fades and lifts [child] in once, after [delay]. For pieces that appear later than their screen
/// (a notice, a result, an error).
class CxAppear extends StatefulWidget {
  const CxAppear({super.key, required this.child, this.delay = Duration.zero, this.dy = 12, this.size = true});
  final Widget child;
  final Duration delay;
  final double dy;

  /// Also grow the space it takes, so what sits below slides down instead of jumping.
  final bool size;
  @override
  State<CxAppear> createState() => _CxAppearState();
}

class _CxAppearState extends State<CxAppear> with SingleTickerProviderStateMixin {
  // The delay is the start of the animation itself, not a timer, so nothing outlives the widget.
  late final _total = widget.delay + Mo.slow;
  late final _c = AnimationController(vsync: this, duration: _total);
  late final _a = CurvedAnimation(
      parent: _c, curve: Interval(widget.delay.inMicroseconds / _total.inMicroseconds, 1, curve: Mo.emphasized));

  @override
  void initState() {
    super.initState();
    _c.forward();
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (Mo.reduced(context)) return widget.child;
    final body = AnimatedBuilder(
      animation: _a,
      child: widget.child,
      builder: (context, child) => Opacity(
        opacity: const Interval(0.1, 1).transform(_a.value),
        alwaysIncludeSemantics: true,
        child: Transform.translate(offset: Offset(0, (1 - _a.value) * widget.dy), child: child),
      ),
    );
    return widget.size ? SizeTransition(sizeFactor: _a, alignment: AlignmentDirectional.topStart, child: body) : body;
  }
}

/// One step of a staggered entrance, driven by a parent controller (see CxScreen).
class CxRise extends StatelessWidget {
  const CxRise({super.key, required this.animation, required this.child, this.dy = 16});
  final Animation<double> animation;
  final Widget child;
  final double dy;
  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: animation,
        child: child,
        builder: (context, child) {
          final v = animation.value;
          if (v >= 1) return child!;
          return Opacity(
              opacity: v.clamp(0.0, 1.0),
              alwaysIncludeSemantics: true, // a screen reader reads the screen at once, not as it arrives
              child: Transform.translate(offset: Offset(0, (1 - v) * dy), child: child));
        },
      );
}

/// Fades its child in while rising [rise] pixels, once, when it first appears. [index] staggers a list: item k
/// starts k * [Mo.stagger] later (capped, so a long list has landed in well under a second). For pieces inside a
/// screen that arrive on their own schedule (an illustration's parts); whole screens use CxScreen's stagger.
class Reveal extends StatefulWidget {
  const Reveal({super.key, required this.child, this.index = 0, this.rise = 14, this.delay = Duration.zero, this.duration = Mo.slow});
  final Widget child;
  final int index;
  final double rise;
  final Duration delay;
  final Duration duration;
  @override
  State<Reveal> createState() => _RevealState();
}

class _RevealState extends State<Reveal> with SingleTickerProviderStateMixin {
  AnimationController? _c;
  late Animation<double> _t;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_c != null) return;
    final wait = widget.delay + Mo.stagger * widget.index.clamp(0, 8);
    final total = wait + widget.duration;
    // one controller covering the wait too (no Timer): the animation runs from the first frame, so tests and the
    // framework see it as in progress until it has landed
    _c = AnimationController(vsync: this, duration: total);
    final start = total.inMicroseconds == 0 ? 0.0 : wait.inMicroseconds / total.inMicroseconds;
    _t = CurvedAnimation(parent: _c!, curve: Interval(start, 1, curve: Mo.decelerate));
    Mo.reduced(context) ? _c!.value = 1 : _c!.forward();
  }

  @override
  void dispose() {
    _c?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => FadeTransition(
        opacity: _t,
        alwaysIncludeSemantics: true,
        child: AnimatedBuilder(
          animation: _t,
          builder: (context, child) => Transform.translate(offset: Offset(0, (1 - _t.value) * widget.rise), child: child),
          child: widget.child,
        ),
      );
}

/// Pops its child in from [from] scale with a small overshoot, after [delay]. Plays once.
class PopIn extends StatefulWidget {
  const PopIn({super.key, required this.child, this.delay = Duration.zero, this.from = 0.6});
  final Widget child;
  final Duration delay;
  final double from;
  @override
  State<PopIn> createState() => _PopInState();
}

class _PopInState extends State<PopIn> with SingleTickerProviderStateMixin {
  AnimationController? _c;
  late Animation<double> _t;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_c != null) return;
    final total = widget.delay + Mo.slow;
    _c = AnimationController(vsync: this, duration: total);
    _t = CurvedAnimation(parent: _c!, curve: Interval(widget.delay.inMicroseconds / total.inMicroseconds, 1, curve: Curves.easeOutBack));
    Mo.reduced(context) ? _c!.value = 1 : _c!.forward();
  }

  @override
  void dispose() {
    _c?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: _t,
        builder: (context, child) => Opacity(
          opacity: _t.value.clamp(0.0, 1.0),
          alwaysIncludeSemantics: true,
          child: Transform.scale(scale: widget.from + (1 - widget.from) * _t.value, child: child),
        ),
        child: widget.child,
      );
}

/// Switches between children with a fade and a short lift; give each child a distinct key.
class CxSwitcher extends StatelessWidget {
  const CxSwitcher({super.key, required this.child, this.duration = Mo.base, this.alignment = Alignment.topLeft, this.axis = Axis.vertical, this.reverse = false});
  final Widget child;
  final Duration duration;
  final Alignment alignment;
  final Axis axis;

  /// Horizontal switches: true when going back, so the new child comes from the left.
  final bool reverse;
  @override
  Widget build(BuildContext context) => AnimatedSwitcher(
        duration: Mo.reduced(context) ? Duration.zero : duration,
        switchInCurve: Mo.emphasized,
        switchOutCurve: Mo.accelerate,
        layoutBuilder: (current, previous) => Stack(alignment: alignment, children: [...previous, ?current]),
        transitionBuilder: (child, a) {
          final entering = child.key == this.child.key;
          final d = axis == Axis.vertical ? 10.0 : 28.0;
          final sign = (entering ? 1 : -1) * (reverse ? -1 : 1);
          final w = AnimatedBuilder(
            animation: a,
            child: child,
            builder: (context, child) => Opacity(
              opacity: a.value.clamp(0.0, 1.0),
              alwaysIncludeSemantics: entering,
              child: Transform.translate(
                  offset: axis == Axis.vertical ? Offset(0, (1 - a.value) * d * sign) : Offset((1 - a.value) * d * sign, 0),
                  child: child),
            ),
          );
          // only the new child is read by a screen reader or takes taps while the old one leaves
          return entering ? w : ExcludeSemantics(child: IgnorePointer(child: w));
        },
        child: child,
      );
}

/// A number that counts to its new value.
class CxCount extends StatelessWidget {
  const CxCount(this.value, {super.key, required this.style, this.pad = 0, this.strut});
  final int value;
  final TextStyle style;
  final int pad;
  final StrutStyle? strut;
  @override
  Widget build(BuildContext context) => TweenAnimationBuilder<double>(
        tween: Tween(end: value.toDouble()),
        duration: Mo.reduced(context) ? Duration.zero : Mo.slow,
        curve: Mo.emphasized,
        builder: (context, v, _) => Text(v.round().toString().padLeft(pad, '0'), style: style, strutStyle: strut),
      );
}

/// Soft rings that grow out from [child] and fade: used for "ringing", "looking for you" and the map dot.
class CxPulse extends StatefulWidget {
  const CxPulse({super.key, required this.child, required this.color, this.on = true, this.spread = 36, this.rings = 2, this.period = const Duration(milliseconds: 1800)});
  final Widget child;
  final Color color;
  final bool on;
  final double spread;
  final int rings;
  final Duration period;
  @override
  State<CxPulse> createState() => _CxPulseState();
}

class _CxPulseState extends State<CxPulse> with SingleTickerProviderStateMixin {
  late final _c = AnimationController(vsync: this, duration: widget.period);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(CxPulse old) {
    super.didUpdateWidget(old);
    _sync();
  }

  void _sync() {
    final run = widget.on && Mo.loops(context);
    if (run && !_c.isAnimating) _c.repeat();
    if (!run && _c.isAnimating) _c.stop();
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => CustomPaint(
        painter: _RingPainter(_c, widget.color, widget.spread, widget.rings, active: widget.on && Mo.loops(context)),
        child: widget.child,
      );
}

class _RingPainter extends CustomPainter {
  _RingPainter(this.t, this.color, this.spread, this.rings, {required this.active}) : super(repaint: t);
  final Animation<double> t;
  final Color color;
  final double spread;
  final int rings;
  final bool active;
  @override
  void paint(Canvas c, Size s) {
    if (!active) return;
    final center = s.center(Offset.zero);
    final r0 = math.min(s.width, s.height) / 2;
    for (var i = 0; i < rings; i++) {
      final p = (t.value + i / rings) % 1.0;
      final e = Curves.easeOut.transform(p);
      c.drawCircle(center, r0 + e * spread, Paint()..color = color.withValues(alpha: (1 - p) * .35));
    }
  }

  @override
  bool shouldRepaint(_RingPainter old) => old.color != color || old.active != active;
}

/// A value that loops 0..1 while [on] (and ambient motion is allowed); 0 otherwise.
/// [times]: play that many cycles each time it turns on, then rest at 0. Decorative motion always sets it; only a
/// live state (looking for a code, a check running) may leave it null and loop until the state ends.
class CxLoop extends StatefulWidget {
  const CxLoop({super.key, required this.builder, this.period = const Duration(milliseconds: 1600), this.on = true, this.times});
  final Widget Function(BuildContext context, double t) builder;
  final Duration period;
  final bool on;
  final int? times;
  @override
  State<CxLoop> createState() => _CxLoopState();
}

class _CxLoopState extends State<CxLoop> with SingleTickerProviderStateMixin {
  late final _c = AnimationController(vsync: this, duration: widget.period);
  bool _played = false; // [times] cycles done since it last turned on

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(CxLoop old) {
    super.didUpdateWidget(old);
    _sync();
  }

  void _sync() {
    if (!widget.on) _played = false;
    final run = widget.on && Mo.loops(context) && !_played;
    if (run && !_c.isAnimating) {
      final times = widget.times;
      if (times == null) {
        _c.repeat();
      } else {
        _c.repeat(count: times).whenCompleteOrCancel(() {
          if (!mounted || !_c.isCompleted) return;
          _played = true;
          _c.value = 0;
        });
      }
    }
    if (!run && _c.isAnimating) {
      _c.stop();
      _c.value = 0;
    }
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(animation: _c, builder: (context, _) => widget.builder(context, _c.value));
}
