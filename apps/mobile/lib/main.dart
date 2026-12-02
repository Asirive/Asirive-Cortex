import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'scope.dart';
import 'screens/auth.dart';
import 'screens/invite.dart';
import 'services.dart';
import 'shell.dart';
import 'screens/intro.dart';
import 'screens/welcome.dart';
import 'session.dart';
import 'theme.dart';
import 'widgets.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  final session = Session(Api(), const SecureStore())..start();
  runApp(CortexApp(session: session));
}

class CortexApp extends StatefulWidget {
  const CortexApp({super.key, required this.session});
  final Session session;
  @override
  State<CortexApp> createState() => _CortexAppState();
}

class _CortexAppState extends State<CortexApp> {
  final navKey = GlobalKey<NavigatorState>();
  StreamSubscription<Uri>? _sub;
  Session get session => widget.session;

  @override
  void initState() {
    super.initState();
    session.services.links.initial().then((u) {
      if (u != null) _open(u);
    });
    _sub = session.services.links.stream.listen(_open);
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }

  /// asirive://verify?token=, asirive://reset?token=, asirive://companion?code=
  Future<void> _open(Uri u) async {
    final nav = navKey.currentState;
    if (nav == null) return;
    final token = u.queryParameters['token'] ?? '';
    switch (u.host) {
      case 'verify':
        try {
          await session.api.verify(token);
          nav.push(
            MaterialPageRoute<void>(
              builder: (_) => const EmailConfirmedScreen(),
            ),
          );
        } on ApiException catch (e) {
          nav.push(
            MaterialPageRoute<void>(
              builder: (_) =>
                  EmailConfirmedScreen(ok: false, message: e.message),
            ),
          );
        }
      case 'reset':
        nav.push(
          MaterialPageRoute<void>(
            builder: (_) => NewPasswordScreen(token: token),
          ),
        );
      case 'companion':
        final c = inviteCodeFrom(u.queryParameters['code'] ?? '');
        if (c != null)
          nav.push(
            MaterialPageRoute<void>(builder: (_) => AcceptScreen(code: c)),
          );
    }
  }

  @override
  Widget build(BuildContext context) => SessionScope(
    session: session,
    child: MaterialApp(
      navigatorKey: navKey,
      title: 'Asirive Cortex',
      debugShowCheckedModeBanner: false,
      theme: Cx.theme(),
      builder: (context, child) => ListenableBuilder(
        listenable: session.prefs,
        builder: (context, _) {
          final width = MediaQuery.sizeOf(context).width;
          final wasW = Cx.w;
          Cx.measure(width);
          if (Cx.high != session.prefs.highContrast || wasW != Cx.w) {
            Cx.high = session.prefs.highContrast;
            // Colours and sizes are read when a widget builds, so ask everything on screen to build again.
            WidgetsBinding.instance.addPostFrameCallback((_) {
              void again(Element e) {
                e.markNeedsBuild();
                e.visitChildren(again);
              }

              (context as Element).visitChildren(again);
            });
          }
          return MediaQuery(
            data: MediaQuery.of(context).copyWith(
              textScaler: TextScaler.linear(session.prefs.textScale),
              boldText: session.prefs.highContrast,
            ),
            child: child!,
          );
        },
      ),
      home: const _Gate(),
    ),
  );
}

/// Chooses the root screen from the session. Pushed screens sit above it, so
/// sign-in pops back to this gate and it swaps to Home (with a cross-fade, not a cut).
class _Gate extends StatelessWidget {
  const _Gate();
  @override
  Widget build(BuildContext context) {
    final s = SessionScope.of(context);
    final (String key, Widget page) = switch (s.phase) {
      Phase.loading => ('loading', const _Splash()),
      Phase.signedIn => ('in', const Shell()),
      Phase.signedOut when s.expired => ('expired', const SignedOutScreen()),
      Phase.signedOut => s.introSeen ? ('welcome', const WelcomeScreen()) : ('intro', const IntroScreen()),
    };
    return AnimatedSwitcher(
      duration: Mo.reduced(context) ? Duration.zero : Mo.slow,
      switchInCurve: Mo.emphasized,
      switchOutCurve: Mo.accelerate,
      // only the new root is read by a screen reader or takes taps while the old one fades out
      transitionBuilder: (child, a) {
        final incoming = child.key == ValueKey(key);
        final w = FadeTransition(
            opacity: a,
            alwaysIncludeSemantics: incoming,
            child: ScaleTransition(scale: Tween<double>(begin: .985, end: 1).animate(a), child: child));
        return incoming ? w : ExcludeSemantics(child: IgnorePointer(child: w));
      },
      child: KeyedSubtree(key: ValueKey(key), child: page),
    );
  }
}

/// Shown while the saved sign-in is checked: the mark builds itself once, then holds.
class _Splash extends StatelessWidget {
  const _Splash();
  @override
  Widget build(BuildContext context) => Scaffold(
        body: Center(
          child: Semantics(label: 'Asirive Cortex, loading', child: const CxLogo(size: 72, animate: true)),
        ),
      );
}
