"""Offline audit probes. Run from the LinuxGram project root. No wx, network or credentials."""
from __future__ import annotations
import ast
import asyncio
from pathlib import Path
from unittest.mock import Mock, AsyncMock

root = Path("src/linuxgram")

def extract(file, names):
    tree = ast.parse((root / file).read_text())
    nodes = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    scope = {"wx": Mock()}
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.targets[0].id in ("_PRIVACY_SETTINGS", "_PRIVACY_RULES", "_SCOPES"):
            scope[node.targets[0].id] = ast.literal_eval(node.value)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), file, "exec"), scope)
    return scope

async def main():
    mentions = extract("ui/chat_panel.py", ["_utf16_len", "build_mention_entities"])["build_mention_entities"]
    for phrase in ("Ann met Ann", "Annual"):
        print(phrase, mentions(phrase, [(123, "Ann")]))
    for name, file in [('send_poll','poll_dialog'),('send_sticker','sticker_dialog')]:
        method = extract('services/message_service.py', [name])[name]
        ui = ast.parse((root / f'ui/{file}.py').read_text())
        call = next(n for n in ast.walk(ui) if isinstance(n, ast.Call) and getattr(n.func,'attr','') == name)
        try:
            task = method(Mock(), *([1]*len(call.args)), **{kw.arg:0 for kw in call.keywords})
            task.close()
            print(name,'signature accepted')
        except TypeError as error:
            print(error)
    s = extract('ui/settings_dialog.py', ['_apply_privacy_rule','_on_apply_privacy','_apply_privacy_async','_apply_scope_notif','_on_apply_notifications'])
    d = Mock()
    d.IsBeingDeleted.return_value = False
    d._priv_choices = {k:Mock() for _,k in s['_PRIVACY_SETTINGS']}
    for c in d._priv_choices.values():
        c.GetSelection.return_value = 0
    key = s['_PRIVACY_SETTINGS'][1][1]
    s['_apply_privacy_rule'](d,key,{'rules':[{'@type':'userPrivacySettingRuleRestrictUsers','user_ids':[123]},{'@type':'userPrivacySettingRuleAllowContacts'}]})
    print('Exception-first phone rule changed initial Everybody selection:',d._priv_choices[key].SetSelection.called)
    d._settings = AsyncMock()
    d._apply_privacy_async = lambda rows:s['_apply_privacy_async'](d, rows)
    s['_on_apply_privacy'](d,None)
    await d._run_async.call_args.args[0]
    print('Apply without edits submitted rules:',d._settings.set_privacy_rules.await_count)
    print('Phone write:',d._settings.set_privacy_rules.await_args_list[1])
    d._scope_mute_cbs = {k:Mock() for _,k in s['_SCOPES']}
    d._scope_prev_cbs = {k:Mock() for _,k in s['_SCOPES']}
    k = s['_SCOPES'][0][1]
    s['_apply_scope_notif'](d,k,{'mute_for':60})
    d._scope_mute_cbs[k].GetValue.return_value=d._scope_mute_cbs[k].SetValue.call_args.args[0]
    s['_on_apply_notifications'](d,None)
    print('60 second mute after Apply:',d._apply_notifications_async.call_args.args[0][0][1])
    f=extract('ui/login_frame.py',['_format_phone_number'])
    d._countries=[('India','IN','+91')]
    d._country_choice.GetSelection.return_value=0
    print('Phone normalization:',f['_format_phone_number'](d,'(123) 456-7890'))
    print('Str.isdigit accepts superscript two:', '²'.isdigit())
    try:
        int('²')
    except ValueError:
        print('int rejects superscript two')
if __name__ == '__main__':
    asyncio.run(main())
