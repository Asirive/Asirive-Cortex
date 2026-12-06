import 'package:flutter/material.dart';

import '../scope.dart';
import '../services.dart';
import '../theme.dart';
import '../ui.dart';
import '../widgets.dart';

String _cap(String s) => s.isEmpty ? s : s[0].toUpperCase() + s.substring(1);

/// Things Cortex remembers: the items it looks out for and notes where it saw them (core/cortex_core/memory).
/// Everything lives on the pocket box, so this screen needs the cable. Words only: photos are never kept.
class MemoryScreen extends StatefulWidget {
  const MemoryScreen({super.key});
  @override
  State<MemoryScreen> createState() => _MemoryScreenState();
}

class _MemoryScreenState extends State<MemoryScreen> {
  final name = TextEditingController();
  final details = TextEditingController();
  List<MemoryItem>? items;
  bool loading = true;
  bool busy = false;
  String? err;
  String? done;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    name.dispose();
    details.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => loading = true);
    final l = await SessionScope.of(context).services.link.memoryItems();
    if (mounted) {
      setState(() {
        items = l;
        loading = false;
      });
    }
  }

  Future<void> _add() async {
    final n = name.text.trim();
    if (n.isEmpty) {
      setState(() => err = 'Type a name first, like water bottle.');
      return;
    }
    setState(() {
      busy = true;
      err = null;
      done = null;
    });
    final why = await SessionScope.of(context).services.link.addMemoryItem(n, details.text.trim());
    if (!mounted) return;
    if (why != null) {
      setState(() {
        busy = false;
        err = _cap(why);
      });
      return;
    }
    name.clear();
    details.clear();
    setState(() {
      busy = false;
      done = 'Added ${n.toLowerCase()}. Cortex will look out for it.';
    });
    await _load();
  }

  Future<void> _remove(MemoryItem i) async {
    final link = SessionScope.of(context).services.link;
    final ok = await confirmSheet(
      context,
      mono: 'Remove',
      title: 'Remove ${i.name}?',
      body: 'Cortex stops looking for it and forgets where it last saw it.',
      confirmLabel: 'Remove',
      onConfirm: () async {
        final why = await link.removeMemoryItem(i.name);
        return why == null ? null : _cap(why);
      },
    );
    if (ok && mounted) {
      setState(() => done = 'Removed ${i.name}.');
      await _load();
    }
  }

  Future<void> _forget() async {
    final link = SessionScope.of(context).services.link;
    final ok = await confirmSheet(
      context,
      mono: 'Forget',
      title: 'Forget where things were?',
      body: 'Cortex forgets every place it saw your things. The list of things stays.',
      confirmLabel: 'Forget all',
      onConfirm: () async {
        final why = await link.forgetMemory();
        return why == null ? null : _cap(why);
      },
    );
    if (ok && mounted) setState(() => done = 'Forgotten. Cortex starts fresh.');
  }

  Widget _item(MemoryItem i) => Semantics(
    container: true,
    label: [_cap(i.name), if (i.details.isNotEmpty) i.details, if (i.builtin) 'built in'].join(', '),
    child: Container(
      constraints: const BoxConstraints(minHeight: 60),
      padding: const EdgeInsets.symmetric(vertical: Cx.s2),
      child: Row(
        children: [
          Expanded(
            child: ExcludeSemantics(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    _cap(i.name),
                    style: Cx.strong.copyWith(fontSize: 16, fontWeight: FontWeight.w600, color: Cx.text),
                  ),
                  if (i.details.isNotEmpty) Text(i.details, style: Cx.small),
                  if (i.builtin) Text('Built in', style: Cx.small),
                ],
              ),
            ),
          ),
          if (!i.builtin)
            Semantics(
              container: true, // its own node: a screen reader reads the item, then offers this button
              button: true,
              label: 'Remove ${i.name}',
              excludeSemantics: true,
              onTap: () => _remove(i),
              child: CxPress(
                onTap: () => _remove(i),
                scale: .9,
                child: const SizedBox(width: 48, height: 48, child: Icon(Icons.close, color: Cx.danger)),
              ),
            ),
        ],
      ),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final l = items;
    return CxScreen(
      children: [
        const CxTop(title: 'Memory'),
        const CxTitle('Things Cortex\nremembers'),
        const CxText(
          'When the glasses see one of these, Cortex notes where it was. Ask "where are my keys?" Only words are kept, never photos, and they stay on your pocket box.',
        ),
        if (loading && l == null)
          const Center(
            child: Padding(
              padding: EdgeInsets.all(Cx.s4),
              child: CircularProgressIndicator(color: Cx.accent),
            ),
          )
        else if (l == null) ...[
          const CxNotice('Plug the pocket box in to this phone with the cable to see and change this list.', error: true),
          CxButton('Try again', outline: true, onTap: _load),
        ] else ...[
          if (done != null) Semantics(liveRegion: true, child: CxNotice(done!)),
          const CxSection('Cortex looks for'),
          CxList(children: [for (final i in l) _item(i)]),
          const CxSection('Add your own'),
          CxField(label: 'Name', controller: name, hint: 'For example water bottle', error: err),
          CxField(label: 'What it looks like (optional)', controller: details, hint: 'For example blue metal', onSubmit: _add),
          CxButton('Add item', onTap: _add, busy: busy),
          const CxSection('Places'),
          CxList(
            children: [CxRow('Forget where things were', detail: 'The list of things stays', color: Cx.danger, chevron: false, onTap: _forget)],
          ),
        ],
      ],
    );
  }
}
