// ignore_for_file: sort_child_properties_last
import 'package:flutter/material.dart';

import '../theme.dart';
import '../ui.dart';
import '../widgets.dart';
import 'auth.dart';
import 'invite.dart';

class WelcomeScreen extends StatelessWidget {
  const WelcomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return CxScreen(children: [
      const CxTop(back: false, trailing: CxLogo(animate: true)),
      SizedBox(
        height: Cx.sz(200),
        child: Semantics(label: 'Cortex glasses and pocket box', image: true, child: const CxHero()),
      ),
      Text('ASIRIVE CORTEX', style: Cx.label),
      const CxTitle("Let's get\nyou started"),
      const CxText('Set up your own Cortex, or join someone who invited you.'),
    ], bottom: [
      Text('I USE CORTEX', style: Cx.label),
      CxButton('Create an account', onTap: () => push(context, const CreateAccountScreen())),
      CxButton('Sign in', outline: true, onTap: () => push(context, const SignInScreen())),
      Padding(padding: const EdgeInsets.only(top: Cx.s3), child: Text('SOMEONE INVITED ME', style: Cx.label)),
      CxButton('Scan or enter invite code', outline: true, icon: Icons.qr_code_scanner, onTap: () => push(context, const ScanScreen())),
    ]);
  }
}
