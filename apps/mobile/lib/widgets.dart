import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'motion.dart';
import 'theme.dart';

export 'motion.dart';

/// Screen shell: side gutter, dark ground, safe area. [bottom] is pinned to the foot of the screen when the
/// content is short, and scrolls with it when not. Content is capped at [Cx.maxContent] and centred, so tablets
/// and unfolded phones keep the phone proportions.
///
/// Every screen enters the same way: its blocks rise and fade in one after another (40ms apart), then the
/// bottom actions. [onRefresh] adds pull-to-refresh.
class CxScreen extends StatefulWidget {
  const CxScreen({super.key, required this.children, this.bottom = const [], this.tab = false, this.gap = Cx.gap, this.onRefresh});
  final double gap;
  final List<Widget> children;
  final List<Widget> bottom;
  final Future<void> Function()? onRefresh;

  /// True on a main tab, which leaves room for the floating nav bar.
  final bool tab;

  @override
  State<CxScreen> createState() => _CxScreenState();
}

class _CxScreenState extends State<CxScreen> with SingleTickerProviderStateMixin {
  static const _step = 40; // ms between blocks
  static const _each = 420; // ms each block takes
  static const _maxSteps = 9;
  late final AnimationController _c;
  late final int _total;

  @override
  void initState() {
    super.initState();
    final n = widget.children.length + widget.bottom.length;
    _total = _each + _step * (n.clamp(1, _maxSteps + 1) - 1);
    _c = AnimationController(vsync: this, duration: Duration(milliseconds: _total));
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (Mo.reduced(context)) {
        _c.value = 1;
      } else {
        _c.forward();
      }
    });
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  Animation<double> _at(int i) {
    final start = _step * i.clamp(0, _maxSteps) / _total;
    final end = (start + _each / _total).clamp(0.0, 1.0);
    return CurvedAnimation(parent: _c, curve: Interval(start, end, curve: Mo.emphasized));
  }

  // Spacing rules, the same on every screen: [gap] between blocks; a section label sits 8 above what it labels.
  List<Widget> _gap(List<Widget> l, int from) => [
        for (var i = 0; i < l.length; i++) ...[
          CxRise(animation: _at(from + i), child: l[i]),
          if (i < l.length - 1 && l[i] is! CxSpace) SizedBox(height: l[i] is CxSection ? Cx.s2 : widget.gap),
        ]
      ];
  List<Widget> _bot(List<Widget> l, int from) => [
        for (var i = 0; i < l.length; i++) ...[
          CxRise(animation: _at(from + i), child: l[i]),
          if (i < l.length - 1) const SizedBox(height: Cx.pair),
        ]
      ];

  /// What a screen reader announces when this screen opens: the big title if there is one, else the small top label.
  String? get _name {
    for (final w in widget.children) {
      if (w is CxTitle) return w.text.replaceAll('\n', ' ');
      if (w is CxTop) {
        final lead = w.lead;
        if (lead is CxTitle) return lead.text.replaceAll('\n', ' ');
      }
    }
    for (final w in widget.children) {
      if (w is CxTop && w.title != null) return w.title;
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final name = widget.tab ? null : _name;
    final body = _body(context);
    if (name == null) return body;
    // Names the screen for TalkBack and VoiceOver as it opens, so focus does not start on "Back" with no context.
    return Semantics(scopesRoute: true, namesRoute: true, explicitChildNodes: true, label: name, child: body);
  }

  Widget _body(BuildContext context) => Scaffold(
        body: LayoutBuilder(
          builder: (context, box) {
            final top = math.max(MediaQuery.paddingOf(context).top + Cx.s1, 28.0);
            final bottomInset = MediaQuery.paddingOf(context).bottom;
            final padBottom = widget.tab ? 104.0 + bottomInset : math.max(Cx.s5, bottomInset + Cx.s4);
            final side = math.max(Cx.margin, (box.maxWidth - Cx.maxContent) / 2);
            Widget scroll = SingleChildScrollView(
              physics: const AlwaysScrollableScrollPhysics(parent: ClampingScrollPhysics()),
              padding: EdgeInsets.fromLTRB(side, top, side, padBottom),
              child: ConstrainedBox(
                constraints: BoxConstraints(minHeight: math.max(0, box.maxHeight - top - padBottom)),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: _gap(widget.children, 0)),
                    if (widget.bottom.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: Cx.s5),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: _bot(widget.bottom, widget.children.length)),
                      ),
                  ],
                ),
              ),
            );
            if (widget.onRefresh != null) {
              scroll = RefreshIndicator(
                onRefresh: widget.onRefresh!,
                color: Cx.ground,
                backgroundColor: Cx.accent,
                edgeOffset: top - 20,
                child: scroll,
              );
            }
            return scroll;
          },
        ),
      );
}

/// The Asirive mark (docs/design/asirive-logo.svg). [animate]: it builds itself once: the yellow square opens, the two
/// traces grow from their ends, the nodes drop in, and the bridge joins them.
class CxLogo extends StatefulWidget {
  const CxLogo({super.key, this.size = 44, this.animate = false});
  final double size;
  final bool animate;
  @override
  State<CxLogo> createState() => _CxLogoState();
}

class _CxLogoState extends State<CxLogo> with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(vsync: this, duration: const Duration(milliseconds: 1100), value: 1);

  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    if (widget.animate && !Mo.reduced(context)) _c.forward(from: 0);
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
        child: SizedBox(width: widget.size, height: widget.size, child: CustomPaint(painter: _LogoPainter(_c))),
      );
}

class _LogoPainter extends CustomPainter {
  _LogoPainter(this.t) : super(repaint: t);
  final Animation<double> t;

  // x, y, w, h (of 100); the edge it grows from (0 left, 1 top, 2 right, 3 bottom); its slot in the build (start, end)
  static const _parts = [
    [20, 20, 20, 40, 3, .18, .52], // left trace grows up
    [60, 40, 20, 40, 1, .26, .60], // right trace grows down
    [20, 70, 20, 10, 1, .50, .74], // left node
    [60, 20, 20, 10, 3, .56, .80], // right node
    [40, 40, 20, 20, 0, .70, 1.0], // bridge joins them
  ];

  double _at(double a, double b) => Curves.easeOutCubic.transform(((t.value - a) / (b - a)).clamp(0.0, 1.0));

  @override
  void paint(Canvas c, Size s) {
    final u = s.width / 100;
    final open = Curves.easeOutBack.transform((t.value / .3).clamp(0.0, 1.0));
    final sq = Rect.fromCenter(center: s.center(Offset.zero), width: s.width * open, height: s.height * open);
    c.drawRect(sq, Paint()..color = Cx.accent);
    final p = Paint()..color = Colors.black;
    for (final r in _parts) {
      final k = _at(r[5].toDouble(), r[6].toDouble());
      if (k == 0) continue;
      final x = r[0] * u, y = r[1] * u, w = r[2] * u, h = r[3] * u;
      c.drawRect(switch (r[4]) {
        0 => Rect.fromLTWH(x, y, w * k, h),
        1 => Rect.fromLTWH(x, y, w, h * k),
        2 => Rect.fromLTWH(x + w * (1 - k), y, w * k, h),
        _ => Rect.fromLTWH(x, y + h * (1 - k), w, h * k),
      }, p);
    }
  }

  @override
  bool shouldRepaint(covariant _LogoPainter old) => old.t != t;
}

/// A 48px round icon button with an outline (back, torch, status, account).
class CxRound extends StatelessWidget {
  const CxRound({super.key, required this.child, required this.label, this.onTap, this.border, this.fill = Cx.surface, this.size = 48, this.toggled});
  final Widget child;
  final String label;
  final VoidCallback? onTap;
  final Color? border;
  final Color fill;
  final double size;
  final bool? toggled;
  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        toggled: toggled,
        label: label,
        excludeSemantics: true,
        onTap: onTap,
        child: CxPress(
          onTap: onTap,
          scale: .9,
          child: AnimatedContainer(
              duration: Mo.of(context, Mo.base),
              curve: Mo.emphasized,
              width: size,
              height: size,
              alignment: Alignment.center,
              decoration: BoxDecoration(color: fill, shape: BoxShape.circle, border: Border.all(color: border ?? Cx.outlineC, width: 1.5)),
              child: child),
        ),
      );
}

class CxBack extends StatelessWidget {
  const CxBack({super.key, this.onTap});
  final VoidCallback? onTap;
  @override
  Widget build(BuildContext context) => CxRound(
        label: 'Back',
        onTap: onTap ?? () => Navigator.of(context).maybePop(),
        child: const SizedBox.expand(child: CustomPaint(painter: _Chevron())),
      );
}

class _Chevron extends CustomPainter {
  const _Chevron();
  @override
  void paint(Canvas c, Size s) {
    final p = Paint()
      ..color = Cx.text
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.2
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    final u = s.width / 41; // inside the 1.5px border
    c.drawPath(Path()..moveTo(23.5 * u, 14.5 * u)..lineTo(16.5 * u, 20.5 * u)..lineTo(23.5 * u, 26.5 * u), p);
  }

  @override
  bool shouldRepaint(covariant CustomPainter old) => false;
}

/// Top row: back button (or logo), a mono label, and anything on the right.
/// [back] null means "show it when there is somewhere to go back to".
class CxTop extends StatelessWidget {
  const CxTop({super.key, this.back, this.onBack, this.title, this.trailing, this.logo = false, this.lead});
  final bool? back;
  final VoidCallback? onBack;
  final String? title;
  final Widget? trailing;
  final bool logo;
  final Widget? lead;
  @override
  Widget build(BuildContext context) {
    final showBack = back ?? (onBack != null || (ModalRoute.of(context)?.canPop ?? false));
    return ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 48),
      child: Row(children: [
        if (showBack) CxBack(onTap: onBack),
        if (showBack && logo) const SizedBox(width: Cx.s3),
        if (logo) const CxLogo(),
        Expanded(
          child: Align(
            alignment: Alignment.centerLeft,
            child: lead ??
                (title == null
                    ? null
                    : Padding(
                        padding: EdgeInsets.only(left: showBack || logo ? Cx.s3 : 0),
                        child: Text(title!.toUpperCase(), maxLines: 2, overflow: TextOverflow.ellipsis, style: Cx.label))),
          ),
        ),
        ?trailing,
      ]),
    );
  }
}

/// Big Anton heading. Scales with the phone width; the person's text size still applies, but capped, because
/// display type is already large (an uncapped 2x would push everything else off the screen).
class CxTitle extends StatelessWidget {
  const CxTitle(this.text, {super.key, this.size = 44, this.height = 1.0, this.color, this.oneLine = false});
  final String text;
  final double size;
  final double height;
  final Color? color;

  /// Names and emails: shrink to fit one line instead of wrapping mid-word.
  final bool oneLine;
  @override
  Widget build(BuildContext context) {
    final s = Cx.sz(size);
    final t = Text(text.toUpperCase(),
        maxLines: oneLine ? 1 : null,
        softWrap: !oneLine,
        textScaler: MediaQuery.textScalerOf(context).clamp(maxScaleFactor: 1.2),
        style: Cx.display.copyWith(fontSize: s, height: height, letterSpacing: s * 0.03, color: color));
    return Semantics(
        header: true,
        child: oneLine ? FittedBox(fit: BoxFit.scaleDown, alignment: Alignment.centerLeft, child: t) : t);
  }
}

class CxText extends StatelessWidget {
  const CxText(this.text, {super.key, this.small = false, this.color});
  final String text;
  final bool small;
  final Color? color;
  @override
  Widget build(BuildContext context) =>
      Text(text, style: (small ? Cx.small : Cx.body).copyWith(color: color));
}

/// The pill button. Grows taller instead of clipping when the person uses large text; the label wraps to two
/// lines before it ever gets cut. Busy swaps the label for a spinner with a cross-fade.
class CxButton extends StatelessWidget {
  const CxButton(this.label, {super.key, required this.onTap, this.outline = false, this.busy = false, this.danger = false, this.icon, this.small = false});
  final IconData? icon;
  final bool small;
  final String label;
  final VoidCallback? onTap;
  final bool outline;
  final bool danger;
  final bool busy;
  @override
  Widget build(BuildContext context) {
    final off = onTap == null;
    final fg = outline ? (danger ? Cx.danger : (off ? Cx.faintC : Cx.text)) : Cx.ground;
    final h = small ? 48.0 : 56.0;
    return Semantics(
      button: true,
      enabled: !off && !busy,
      label: busy ? '$label, working' : label,
      excludeSemantics: true,
      onTap: busy ? null : onTap,
      child: CxPress(
        onTap: busy ? null : onTap,
        scale: .97,
        child: AnimatedContainer(
          duration: Mo.of(context, Mo.base),
          curve: Mo.emphasized,
          constraints: BoxConstraints(minHeight: h),
          padding: const EdgeInsets.symmetric(horizontal: Cx.s5, vertical: Cx.s2),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: outline ? Colors.transparent : (off ? Cx.outlineC : Cx.accent),
            borderRadius: BorderRadius.circular(h / 2),
            border: outline ? Border.all(color: danger ? Cx.danger : Cx.outlineC, width: 1.5) : null,
          ),
          child: AnimatedSwitcher(
            duration: Mo.reduced(context) ? Duration.zero : Mo.base,
            switchInCurve: Mo.emphasized,
            transitionBuilder: (c, a) => FadeTransition(opacity: a, child: ScaleTransition(scale: Tween<double>(begin: .8, end: 1).animate(a), child: c)),
            child: busy
                ? SizedBox(
                    key: const ValueKey('busy'),
                    width: 22,
                    height: 22,
                    child: CircularProgressIndicator(strokeWidth: 2.5, color: fg))
                : Row(key: const ValueKey('label'), mainAxisSize: MainAxisSize.min, children: [
                    if (icon != null) ...[Icon(icon, size: 20, color: fg), const SizedBox(width: Cx.s2)],
                    Flexible(
                      child: Text(label,
                          textAlign: TextAlign.center,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: small ? 16 : 17, height: 1.2, fontWeight: FontWeight.w700, color: fg)),
                    ),
                  ]),
          ),
        ),
      ),
    );
  }
}

class CxChip extends StatelessWidget {
  const CxChip(this.label, {super.key, this.on = false});
  final String label;
  final bool on;
  @override
  Widget build(BuildContext context) => AnimatedContainer(
        duration: Mo.of(context, Mo.base),
        curve: Mo.emphasized,
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: Cx.s1),
        decoration: BoxDecoration(color: on ? Cx.accent : Cx.chipFill, borderRadius: BorderRadius.circular(99)),
        child: AnimatedDefaultTextStyle(
            duration: Mo.of(context, Mo.base),
            style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 12, fontWeight: FontWeight.w700, color: on ? Cx.ground : Cx.text),
            child: Text(label)),
      );
}

class CxTile extends StatelessWidget {
  const CxTile({super.key, required this.child, this.minHeight = 0, this.semanticLabel, this.onTap, this.color, this.border});
  final Widget child;
  final double minHeight;
  final String? semanticLabel;

  /// Makes the whole tile a pressable button.
  final VoidCallback? onTap;
  final Color? color;
  final Color? border;
  @override
  Widget build(BuildContext context) {
    Widget box = AnimatedContainer(
      duration: Mo.of(context, Mo.base),
      curve: Mo.emphasized,
      constraints: BoxConstraints(minHeight: minHeight),
      padding: Cx.pad,
      decoration: BoxDecoration(
          color: color ?? Cx.surface,
          borderRadius: BorderRadius.circular(Cx.tileRadius),
          border: border == null ? null : Border.all(color: border!, width: 1.5)),
      child: child,
    );
    if (onTap != null) box = CxPress(onTap: onTap, scale: .975, child: box);
    if (semanticLabel == null) return box;
    return Semantics(container: true, button: onTap != null, label: semanticLabel, excludeSemantics: onTap != null, onTap: onTap, child: box);
  }
}

class CxField extends StatefulWidget {
  const CxField({
    super.key,
    required this.label,
    required this.controller,
    this.hint,
    this.obscure = false,
    this.keyboard,
    this.error,
    this.autofill,
    this.help,
    this.onSubmit,
    this.lines = 1,
    this.code = false,
  });
  final String label;
  final TextEditingController controller;
  final String? hint;
  final bool obscure;
  final TextInputType? keyboard;
  final String? error;
  final String? help;
  final Iterable<String>? autofill;
  final VoidCallback? onSubmit;
  final int lines;
  final bool code;

  @override
  State<CxField> createState() => _CxFieldState();
}

class _CxFieldState extends State<CxField> {
  late bool hidden = widget.obscure;

  @override
  Widget build(BuildContext context) {
    final multi = widget.lines > 1;
    final code = widget.code;
    final err = widget.error;
    final border = err == null ? Cx.outlineC : Cx.danger; // 3:1 against the page, so the field's edge can be seen
    OutlineInputBorder ob(Color c, double w) => OutlineInputBorder(
        borderRadius: BorderRadius.circular(multi ? Cx.tileRadius : (code ? 32 : 26)), borderSide: BorderSide(color: c, width: w));
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      ExcludeSemantics(child: Padding(padding: const EdgeInsets.only(left: Cx.s2, bottom: Cx.s2), child: Text(widget.label.toUpperCase(), style: Cx.label))),
      // Height comes from the padding around the text, so it stays 52 (64 for codes) at normal size and
      // grows with large text instead of clipping it.
      Builder(
        builder: (context) => Semantics(
          label: widget.label, // the visible label above is not tied to the box, so name the box itself
          child: TextField(
          controller: widget.controller,
          obscureText: hidden,
          keyboardType: multi ? TextInputType.multiline : widget.keyboard,
          minLines: multi ? widget.lines : null,
          maxLines: multi ? widget.lines : 1,
          textAlign: code ? TextAlign.center : TextAlign.start,
          autofillHints: widget.autofill,
          textCapitalization: code ? TextCapitalization.characters : TextCapitalization.none,
          onSubmitted: widget.onSubmit == null ? null : (_) => widget.onSubmit!(),
          style: code
              ? const TextStyle(fontFamily: 'JetBrainsMono', fontSize: 24, letterSpacing: 4.8, color: Cx.accent, fontWeight: FontWeight.w500)
              : const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 16, color: Cx.text, fontWeight: FontWeight.w500),
          decoration: InputDecoration(
            hintText: widget.hint,
            hintStyle: TextStyle(color: Cx.faintC, letterSpacing: code ? 4.8 : 0),
            contentPadding: EdgeInsets.symmetric(horizontal: 20, vertical: multi ? Cx.s4 : (code ? 17 : 16)),
            filled: true,
            fillColor: Cx.surface,
            isDense: true,
            enabledBorder: ob(border, 1.5),
            focusedBorder: ob(err == null ? Cx.accent : Cx.danger, 2),
            suffixIcon: widget.obscure
                ? Semantics(
                    button: true,
                    label: hidden ? 'Show password' : 'Hide password',
                    excludeSemantics: true,
                    onTap: () => setState(() => hidden = !hidden),
                    child: CxPress(
                      onTap: () => setState(() => hidden = !hidden),
                      scale: .9,
                      child: SizedBox(
                        width: 56,
                        height: 48,
                        child: Icon(hidden ? Icons.visibility_outlined : Icons.visibility_off_outlined, size: 20, color: Cx.faintC),
                      ),
                    ),
                  )
                : null,
          ),
        ),
        ),
      ),
      AnimatedSize(
        duration: Mo.of(context, Mo.base),
        curve: Mo.emphasized,
        alignment: Alignment.topLeft,
        child: err != null
            ? Padding(
                key: ValueKey(err),
                padding: const EdgeInsets.only(left: Cx.s2, top: Cx.s2),
                child: CxAppear(size: false, dy: -4, child: Semantics(liveRegion: true, child: Text(err, style: Cx.small.copyWith(color: Cx.danger)))))
            : widget.help != null
                ? Padding(padding: const EdgeInsets.only(left: Cx.s2, top: Cx.s2), child: Text(widget.help!, style: Cx.small))
                : const SizedBox(width: double.infinity),
      ),
    ]);
  }
}

/// A real checkbox, 26px, yellow when on.
class CxCheck extends StatelessWidget {
  const CxCheck({super.key, required this.value, required this.onChanged, required this.label});
  final bool value;
  final ValueChanged<bool> onChanged;
  final String label;
  @override
  Widget build(BuildContext context) => Semantics(
        checked: value,
        label: label,
        excludeSemantics: true,
        onTap: () => onChanged(!value),
        child: CxPress(
          scale: .98,
          onTap: () => onChanged(!value),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: Cx.s2, vertical: Cx.s1),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              AnimatedContainer(
                duration: Mo.of(context, Mo.base),
                curve: Mo.emphasized,
                width: 26,
                height: 26,
                margin: const EdgeInsets.only(top: 2),
                decoration: BoxDecoration(
                    color: value ? Cx.accent : Cx.surface,
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(color: value ? Cx.accent : Cx.outlineC, width: 1.5)),
                child: AnimatedScale(
                  scale: value ? 1 : 0,
                  duration: Mo.of(context, Mo.base),
                  curve: Curves.easeOutBack,
                  child: const Icon(Icons.check, size: 20, color: Cx.ground),
                ),
              ),
              const SizedBox(width: Cx.s3),
              Expanded(child: Text(label, style: Cx.body.copyWith(fontSize: 14))),
            ]),
          ),
        ),
      );
}

/// Numbered step row: state 'todo' (grey ring), 'now' (yellow ring), 'done' (yellow fill, tick).
class CxStep extends StatelessWidget {
  const CxStep(this.n, this.title, this.sub, {super.key, this.state = 'todo'});
  final int n;
  final String title;
  final String? sub;
  final String state;
  @override
  Widget build(BuildContext context) {
    final done = state == 'done', now = state == 'now';
    return Semantics(
      container: true,
      label: '${done ? 'Done. ' : ''}Step $n. $title${sub == null ? '' : '. $sub'}',
      excludeSemantics: true,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: Cx.s2),
        child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
          CxPulse(
            on: now,
            color: Cx.accent,
            spread: 10,
            rings: 1,
            period: const Duration(milliseconds: 2000),
            child: AnimatedContainer(
              duration: Mo.of(context, Mo.slow),
              curve: Mo.emphasized,
              width: 34,
              height: 34,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: done ? Cx.accent : Cx.ground,
                  border: Border.all(color: done || now ? Cx.accent : Cx.outlineC, width: 1.5)),
              child: AnimatedSwitcher(
                duration: Mo.of(context, Mo.base),
                transitionBuilder: (c, a) => ScaleTransition(scale: a, child: c),
                child: done
                    ? const Icon(Icons.check, key: ValueKey('done'), size: 18, color: Cx.ground)
                    : Text('$n', key: ValueKey('n$now'), style: TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 14, fontWeight: FontWeight.w700, color: now ? Cx.accent : Cx.faintC)),
              ),
            ),
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 16, fontWeight: FontWeight.w600, color: Cx.text)),
              if (sub != null) Padding(padding: const EdgeInsets.only(top: 2), child: Text(sub!, style: Cx.small)),
            ]),
          ),
        ]),
      ),
    );
  }
}

/// Pill used in the helper top bar: a yellow capsule or coral text link.
class CxPill extends StatelessWidget {
  const CxPill(this.label, {super.key, this.icon});
  final String label;
  final IconData? icon;
  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: Cx.s3, vertical: 7),
        decoration: BoxDecoration(color: Cx.accent, borderRadius: BorderRadius.circular(99)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          if (icon != null) ...[Icon(icon, size: 14, color: Cx.ground), const SizedBox(width: 6)],
          Flexible(child: Text(label, overflow: TextOverflow.ellipsis, style: const TextStyle(fontFamily: 'SpaceGrotesk', fontSize: 13, fontWeight: FontWeight.w700, color: Cx.ground))),
        ]),
      );
}

class CxPager extends StatelessWidget {
  const CxPager({super.key, required this.step, this.of = 4});
  final int step;
  final int of;
  @override
  Widget build(BuildContext context) => Semantics(
        label: 'Step $step of $of',
        child: ExcludeSemantics(
          child: Row(children: [
            for (var i = 1; i <= of; i++)
              AnimatedContainer(
                duration: Mo.of(context, Mo.slow),
                curve: Mo.emphasized,
                margin: const EdgeInsets.only(right: 6),
                height: 6,
                width: i == step ? 28 : 8,
                decoration: BoxDecoration(
                    color: i <= step ? Cx.accent.withValues(alpha: i == step ? 1 : .45) : Cx.outlineC, borderRadius: BorderRadius.circular(3)),
              ),
          ]),
        ),
      );
}

/// Text link, 48px high touch target.
class CxLink extends StatelessWidget {
  const CxLink(this.label, {super.key, required this.onTap, this.semanticLabel});
  final String label;
  final String? semanticLabel;
  final VoidCallback onTap;
  @override
  Widget build(BuildContext context) => Semantics(
        button: true,
        label: semanticLabel ?? label,
        excludeSemantics: true,
        onTap: onTap,
        child: CxPress(
          onTap: onTap,
          scale: .94,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 48, minWidth: 48),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: Cx.s2),
              child: Center(
                  widthFactor: 1,
                  child: Text(label,
                      style: const TextStyle(
                          fontFamily: 'SpaceGrotesk',
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: Cx.text))),
            ),
          ),
        ),
      );
}

/// Extra space on top of the normal gap (the mockups' margin-top). The gap after it is skipped.
class CxSpace extends StatelessWidget {
  const CxSpace(this.h, {super.key});
  final double h;
  @override
  Widget build(BuildContext context) => SizedBox(height: h);
}

/// Section label above a list, e.g. ACCOUNT. Sits [top] further from the block above than the normal gap.
class CxSection extends StatelessWidget {
  const CxSection(this.text, {super.key, this.top = Cx.s2});
  final String text;
  final double top;
  @override
  Widget build(BuildContext context) => Padding(padding: EdgeInsets.only(left: Cx.s2, top: top), child: Semantics(header: true, child: Text(text.toUpperCase(), style: Cx.label)));
}

/// Slider drawn as in the mockups: 6px track, yellow fill, 26px thumb (which grows while held).
class CxSlider extends StatefulWidget {
  const CxSlider({super.key, required this.label, required this.value, required this.valueText, required this.onChanged, this.steps = 20});
  final String label;
  final double value; // 0..1
  final String valueText;
  final ValueChanged<double> onChanged;
  final int steps;
  @override
  State<CxSlider> createState() => _CxSliderState();
}

class _CxSliderState extends State<CxSlider> {
  bool held = false;
  @override
  Widget build(BuildContext context) => Semantics(
        slider: true,
        label: widget.label,
        value: widget.valueText,
        increasedValue: widget.valueText,
        decreasedValue: widget.valueText,
        onIncrease: () => widget.onChanged((widget.value + 1 / widget.steps).clamp(0, 1)),
        onDecrease: () => widget.onChanged((widget.value - 1 / widget.steps).clamp(0, 1)),
        excludeSemantics: true,
        child: LayoutBuilder(
          builder: (context, box) {
            final w = box.maxWidth;
            final v = widget.value;
            void at(double dx) => widget.onChanged(((dx - 13) / (w - 26)).clamp(0, 1));
            return GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapDown: (d) => at(d.localPosition.dx),
              onHorizontalDragStart: (_) => setState(() => held = true),
              onHorizontalDragEnd: (_) => setState(() => held = false),
              onHorizontalDragCancel: () => setState(() => held = false),
              onHorizontalDragUpdate: (d) => at(d.localPosition.dx),
              child: SizedBox(
                height: 48,
                child: Stack(alignment: Alignment.centerLeft, children: [
                  Container(height: 6, decoration: BoxDecoration(color: Cx.outlineC, borderRadius: BorderRadius.circular(3))),
                  Container(height: 6, width: 13 + v * (w - 26), decoration: BoxDecoration(color: Cx.accent, borderRadius: BorderRadius.circular(3))),
                  Positioned(
                    left: v * (w - 26),
                    child: AnimatedScale(
                      scale: held ? 1.2 : 1,
                      duration: Mo.of(context, Mo.fast),
                      curve: Mo.emphasized,
                      child: Container(width: 26, height: 26, decoration: BoxDecoration(shape: BoxShape.circle, color: Cx.text, border: Border.all(color: Cx.accent, width: 3))),
                    ),
                  ),
                ]),
              ),
            );
          },
        ),
      );
}

/// The grouped list from the mockups: surface card, rows with dividers.
class CxList extends StatelessWidget {
  const CxList({super.key, required this.children, this.padding = const EdgeInsets.symmetric(horizontal: 14, vertical: 4)});
  final List<Widget> children;
  final EdgeInsets padding;
  @override
  Widget build(BuildContext context) => Container(
        padding: padding,
        decoration: BoxDecoration(color: Cx.surface, borderRadius: BorderRadius.circular(Cx.tileRadius)),
        child: Column(children: [
          for (var i = 0; i < children.length; i++) ...[
            children[i],
            if (i < children.length - 1) Divider(color: Cx.lineC, height: 1, thickness: 1),
          ],
        ]),
      );
}

/// A dashed outline panel (privacy notes and waiting invites in the mockups).
class CxDashed extends StatelessWidget {
  const CxDashed({super.key, required this.child, this.padding = EdgeInsets.zero});
  final Widget child;
  final EdgeInsets padding;
  @override
  Widget build(BuildContext context) => CustomPaint(
        foregroundPainter: _DashPainter(Cx.outlineC),
        child: Padding(padding: padding, child: child),
      );
}

class _DashPainter extends CustomPainter {
  _DashPainter(this.color);
  final Color color;
  @override
  void paint(Canvas canvas, Size size) {
    final path = Path()..addRRect(RRect.fromRectAndRadius((Offset.zero & size).deflate(.75), const Radius.circular(Cx.tileRadius)));
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5
      ..color = color;
    for (final m in path.computeMetrics()) {
      for (var d = 0.0; d < m.length; d += 9) {
        canvas.drawPath(m.extractPath(d, d + 5), paint);
      }
    }
  }

  @override
  bool shouldRepaint(_DashPainter old) => old.color != color;
}

/// The yellow rounded-square icon used on result screens ("check your email", "confirmed"). Pops in.
class CxIconBadge extends StatelessWidget {
  const CxIconBadge(this.icon, {super.key, this.size = 84, this.round = false, this.color = Cx.accent});
  final IconData icon;
  final double size;
  final bool round;
  final Color color;
  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.centerLeft,
        child: ExcludeSemantics(
          child: TweenAnimationBuilder<double>(
            tween: Tween(begin: Mo.reduced(context) ? 1 : 0, end: 1),
            duration: const Duration(milliseconds: 620),
            curve: Curves.easeOutBack,
            builder: (context, v, child) => Transform.scale(scale: .5 + .5 * v, child: Opacity(opacity: v.clamp(0.0, 1.0), child: child)),
            child: Container(
              width: Cx.sz(size),
              height: Cx.sz(size),
              decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(round ? size : 26)),
              child: Icon(icon, size: Cx.sz(size) * .46, color: Cx.ground),
            ),
          ),
        ),
      );
}

/// The glasses + pocket module picture on Home: floats in, then drifts gently up and down.
class CxHero extends StatelessWidget {
  const CxHero({super.key});
  @override
  Widget build(BuildContext context) => Center(
        child: PopIn(
          from: .9,
          delay: const Duration(milliseconds: 80),
          child: Image.asset('assets/images/hero.png', fit: BoxFit.contain, excludeFromSemantics: true),
        ),
      );
}

/// A card pinned to the bottom of a full-screen view (map screens). Slides up when the screen opens.
class CxSheetCard extends StatelessWidget {
  const CxSheetCard({super.key, required this.child, this.padding, this.decoration});
  final Widget child;
  final EdgeInsetsGeometry? padding;
  final Decoration? decoration;
  @override
  Widget build(BuildContext context) => CxAppear(
        dy: 48,
        size: false,
        delay: const Duration(milliseconds: 160),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: Cx.maxContent),
          child: Container(padding: padding, decoration: decoration, child: child),
        ),
      );
}
