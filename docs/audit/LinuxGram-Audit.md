# LinuxGram 2.3.0 accessibility and behavior audit

29 December 2026 · LinuxGram 499caf2 · sibling Unigram 89e5915 · English

## Remediation status (updated 30 December 2026)

- **Audit findings (`NV-001`–`NV-100`):** 100 / 100 **Complete** in source code (19 with direct toolkit-free unit tests in `tests/test_audit_fixes.py`; the remaining wx/GTK/Orca/live-TDLib checks require a desktop environment with both `wx` and `msgspec`/`pytest`).
- **Top recommended parity additions (`Parity.csv`):**
  - `UG-049` (`getForumTopicLink`): **Complete** — `ChatService.get_forum_topic_link` + **Copy Link** button in `TopicsDialog`.
  - `UG-073` (`getMessageReadDate`): **Complete** — `MessageService.get_message_read_date` + `format_message_read_date` + **Read time…** menu action for outgoing private chat messages in `ConversationPanel`.
  - `UG-075` (`getPollVoters`): **Complete** — `MessageService.get_poll_voters` + **View Voters** button for non-anonymous polls in `ViewPollDialog`.
  - `UG-092` (`reorderChatFolders`): **Complete** — `ChatService.reorder_chat_folders` + **Move Up** / **Move Down** buttons in `FolderManagerDialog`.
  - `UG-162` (`setUserNote`): **Complete** — `ChatService.set_user_note` + **Note** row and **Set Note…** menu action in `ProfileDialog`.
  - `UG-068` (`getChatMessageCalendar`): **Partial** — `MessageService.get_chat_message_calendar` added and schema-checked (calendar UI dialog not yet wired).
- **Not claimed:** No live Telegram sign-in, live message sending, Orca/ATK screen-reader capture, or wxGTK visual inspection was run in this headless container.

## Read this first

**Protect account settings before adding features.** In an isolated simulation, applying unchanged privacy defaults generated six writes. A phone-number exception followed by a contacts-only rule became Allow All. This demonstrates a possible request, not a change to a real account. Avoid applying privacy or notification settings on a live account until NV-001, NV-002, NV-005 and NV-021 are addressed.

The register has 100 independently numbered findings. 9 have offline probe evidence, 3 were observed locally, 60 follow from source inspection and 28 are hypotheses requiring reproduction. Some are usability shortcomings. These are not 100 verified production bugs. The 179 Unigram candidates in Parity.csv are separate. Several operations can belong to one feature.

## Gemini handoff

Work on one NV ID at a time. Start with NV-001 and NV-002 together because they share a write path. Then NV-005, NV-021, NV-003, NV-004, NV-073 and NV-074. Read the named methods at the recorded revision, trace caller and callee, write a failing regression test, implement the smallest fix, rerun related tests and report changed paths. For a hypothesis, reproduce first or record why it is unsupported. Keep a working keyboard fallback. Never test destructive operations against a live account. Do not turn UG rows into fixes without checking for an equivalent feature first.

P0 means address before live settings use. P1 means prioritize before release. P2 covers bounded defects, recovery and usability. Source findings identify specific behavior in code. Predicted user impact still needs validation. An offline probe exercises isolated functions, input conversion or call signatures with synthetic inputs, not a complete desktop workflow.

## Tab order and interface comparison

The reference paths below start in Unigram/Telegram/Views. LinuxGram UI paths start in src/linuxgram/ui. These are design comparisons based on source. Runtime tab sequences, screen-reader output and rendered layout were not observed.

1. **Folder tabs.** MainPage.xaml lines 181–190 and 526–541 define side and top folder navigation. MainPage.xaml.cs lines 1194 and 1284 manage their visibility. LinuxGram main_frame.py lines 234–252 and 670–695 use one named Choice with counts. Keep the compact choice and add an optional horizontal row. Tab should enter the selected folder once, arrows move within it, and Enter activates it. Keep Ctrl+1–9 and restore the last chat per folder. Test ten folders and deletion of the active folder.
2. **Main commands.** MainPage.xaml lines 327–333, 473–495 name the menu, new conversation, proxy and lock actions. LinuxGram main_frame.py lines 230–270 put search, filters, Contacts and Settings in the sidebar. Add one named New conversation command and a searchable overflow menu. Expose unavailable lock functionality only after local locking is implemented. Confirm labels at 200% text size.
3. **Search.** MainPage.xaml lines 374 and 507 separate the search box from results. LinuxGram main_frame.py lines 1020–1183 support Up, Down, Enter and Ctrl+Page Down. Keep the filter immediately after the field. Announce one settled result count. Restore the same result by chat and message ID on Back. Check a delayed search, no results and paging.
4. **Pane switching.** ChatView.xaml.cs lines 1980–2020 check open popups and focus before moving to a visible message. LinuxGram main_frame.py lines 474–483 and 521–524 switch layout at 1020 DIP and target the list. Remember the last meaningful control per pane. Test F6 in both directions while typing, during join prompts and when reducing width to 1019 DIP. Never leave focus on a hidden control.
5. **Message actions.** ChatView.xaml lines 92–94 and 172–174 use local tab navigation settings. LinuxGram chat_panel.py lines 1051–1105 and 3986–3993 route Tab to message actions. Keep one list stop, then links and buttons in reading order, then bot keyboard, composer and attachment actions. Reverse with Shift+Tab. Verify a message with no actions, two links, an inline keyboard and a read-only chat. A focus change must never activate a link.
6. **Selection speech.** LinuxGram chat_panel.py lines 665–699 already avoid an explicit UnselectAll. Current item, selection and native GTK cursor can still generate separate events. Record Orca or Linda output with application speech both on and off. Move across ten rows, jump to a reply, prepend history and return. Require one correct message per move. Preserve intentional Ctrl+Space feedback. Do not suppress legitimate selection state globally.
7. **Autocomplete and recording.** Unigram ChatView.xaml.cs around 2022 checks autocomplete before leaving the editor. LinuxGram chat_panel.py lines 2907–2986 competes with the frame hook. Prefer popup dismissal, then recording cancellation, reply cancellation and navigation. Check Escape and Shift+Tab at every stage and ensure Ctrl+R cannot send by repeat.
8. **Media and calls.** MainPage.xaml lines 347 and 625 expose playback headers. LinuxGram media_bar.py lines 43–101 and call_bar.py lines 44–60 expose named controls. Keep banners outside normal message traversal until invoked. When a call ends, return to the previous live control. Test simultaneous playback and incoming calls without focus theft.
9. **Settings.** Unigram Settings/SettingsShortcutsPage.xaml lines 59 and 146 names shortcut rows and search. LinuxGram shortcut_help.py lines 56–75 offers a searchable list. Add context, conflict detection and reset for editable shortcuts. In settings_dialog.py lines 420–458 keep category browsing separate from entering the category. Provide a predictable route back to the selected category.
10. **Privacy and appearance.** Unigram includes separate Settings/Privacy views, SettingsPasscodePage.xaml, SettingsNightModePage.xaml and SettingsLanguagePage.xaml. LinuxGram settings_dialog.py lines 134–381 groups preferences into categories. Prioritize an exception-aware rule editor and a review of pending changes before broader themes or localization. Verify high contrast, long translations and keyboard reachability on small windows.

## Coverage and limitations

The comparison scanned 79 Python modules under src/linuxgram and inventoried 338 Unigram Views XAML files. UnigramViews.csv counts literal markup only. Source order does not establish runtime Tab order. Templates, styles and native names can supply accessibility elsewhere. The comparison did not run Unigram or validate every view manually.

Parity.csv identifies C# constructor names found in Unigram source, also present as whole strings in the installed TDLib 1.8.72 library, and absent as case-insensitive contiguous strings in LinuxGram Python source. Obvious UI-only names and known dynamic search filters were excluded. A string match does not prove API availability, entitlement or an absent user workflow. Inspect dynamic names, wrappers, platform limits and build conditions. A source reference may be conditional or dormant. Start with reorderChatFolders, setUserNote, getPollVoters, getChatMessageCalendar, getMessageReadDate and getForumTopicLink. Treat paid, wallet and business operations as optional product decisions.

Run python3 docs/audit/probes.py from the repository root to replay synthetic probes at this revision. The probes extract methods without initializing the app. They print observations and are not a permanent passing test suite. The selected Python 3.15 test run covered action_panel_plan, scroll_anchor, message_window, prefetch_window, tdlib_request_schema and version_consistency under tests/test_*.py. 36 passed and 5 skipped because wx was unavailable to that interpreter. The broader run did not finish. The default collection also encountered generated build files. Use tests/ explicitly. No live sign-in, message delivery, paid action, call, accessibility bus capture or visual inspection was performed.

## Individual findings

### NV-001 · Privacy exceptions disappear on Apply — [COMPLETE]

P0 · Offline probe · `src/linuxgram/ui/settings_dialog.py:528-558`

Supply a phone rule excluding a user followed by Allow Contacts. Only the first rule is inspected and a singleton replaces the list.

**Acceptance.** Round-trip the entire ordered rule set. Changing another setting must leave the phone rules byte-for-byte intact.

### NV-002 · Unloaded privacy fields default to Everybody — [COMPLETE]

P0 · Offline probe · `src/linuxgram/ui/settings_dialog.py:189-199,483-488,544-558`

Delay or fail one privacy fetch and apply a different setting. The mock submitted six settings including AllowAll for the phone.

**Acceptance.** Disable uninitialized fields and send only explicit changes. No edits must produce zero writes.

### NV-003 · Creating polls and quizzes raises TypeError — [COMPLETE]

P1 · Offline probe · `src/linuxgram/ui/poll_dialog.py:90-97`

Even with thread ID zero the dialog passes message_thread_id to services/message_service.py:433 which rejects it.

**Acceptance.** Support the parameter and map topic_id like send_text. Test a private poll and a forum quiz.

### NV-004 · Sending a sticker raises TypeError — [COMPLETE]

P1 · Offline probe · `src/linuxgram/ui/sticker_dialog.py:138-143`

The dialog always passes message_thread_id but services/message_service.py:802 does not accept it.

**Acceptance.** Add topic support while retaining reply_to. Verify both with a fake gateway.

### NV-005 · A temporary mute becomes effectively permanent — [COMPLETE]

P1 · Offline probe · `src/linuxgram/ui/settings_dialog.py:666-693`

Load mute_for 60 and apply notifications. The resulting write uses 2147483647 seconds.

**Acceptance.** Preserve untouched mute deadlines. Toggling previews alone must not extend a mute.

### NV-006 · Launcher chooses a stale virtual environment — [COMPLETE]

P1 · Local environment · `run-linux:10-19,72`

./run-linux --version failed importing linuxgram. The Linux environment points to Python 3.14 while its installed packages are under python3.12.

**Acceptance.** Validate the chosen interpreter and package before launch. Give an actionable rebuild command for stale environments.

### NV-007 · Old bundled wx shadows working system wx — [COMPLETE]

P1 · Local environment · `run-linux:33-50`

PYTHONPATH=src ./run-linux --check failed on wx._core. System Python alone imported wx 4.2.4.

**Acceptance.** Probe the bundled extension with this interpreter before exporting paths. Test an ABI mismatch with working OS wx.

### NV-008 · wx discovery reports success without loading the extension — [COMPLETE]

P1 · Local environment · `src/linuxgram/__init__.py:10-34,52-60`

The Python 3.15 environment returned True from _attach_system_wx then failed importing wx._core.

**Acceptance.** Use an isolated import probe and fall through to a verified interpreter when it fails.

### NV-009 · Permissions worker reads a live wx control — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/group_manage_dialog.py:919-934`

Click Apply then change or close slow mode during the network request. GetSelection runs on the worker identified in app.py:103-112.

**Acceptance.** Capture the delay on the GUI thread before dispatch. A delayed response must use the original selection.

### NV-010 · Topic drafts save against the parent chat — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:1416-1433`

Close a topic with unsent text. services/chat_service.py:92-126 sends topic_id None.

**Acceptance.** Key drafts by chat and topic on load, update and close. Alternate two topics and reopen both.

### NV-011 · Voice notes omit the topic and reply target — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:5199-5205`

Record from a reply inside a topic. Only chat, path and duration reach send_voice_note, which accepts extra context at services/message_service.py:397.

**Acceptance.** Snapshot both IDs at record start. Assert topic and reply in the request.

### NV-012 · Inline bot result loses the topic — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:3322-3328`

Choose a result in a forum. send_inline_result receives a reply ID but no thread ID.

**Acceptance.** Pass the original topic through services/message_service.py:756. Verify the destination before clearing input.

### NV-013 · Topic history uses chat-wide requests — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:1625-1643,1873-1912`

Open two forum topics with interleaved messages. get_chat_history has no topic parameter.

**Acceptance.** Use the installed schema’s topic history route for open and paging. Assert no unrelated rows.

### NV-014 · Comment threads and forum topics share one destination type — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:3473-3479`

A comment thread ID enters open_chat and services/message_service.py:189-193 maps positive IDs to messageTopicForum.

**Acceptance.** Verify with a channel discussion and a forum. Preserve distinct thread types throughout replies.

### NV-015 · Switching conversations can leave recording active — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:1416-1433,5160-5205`

Record in A, move to the sidebar and open B. Close does not end capture and stop uses the original chat ID.

**Acceptance.** Block the switch or offer discard and stay. Never send across a switch without identifying the recipient.

### NV-016 · Ctrl+R can start recording from sidebar search — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/main_frame.py:548-550`

With a conversation visible focus search and press Ctrl+R. The hook checks visibility but not focus.

**Acceptance.** Limit recording to the intended conversation controls. Search must not activate the microphone.

### NV-017 · Holding Ctrl+R can trigger stop and send — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/main_frame.py:548-550`

Simulate repeated keydown. The toggle lacks the repeat guard used for Space in chat_panel.py:3993.

**Acceptance.** Ignore repeat events. One physical press must trigger one transition.

### NV-018 · Unread jump can mark everything read on an empty result — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:5524-5538`

Return zero matches or a zero message ID with an unread counter. Navigation calls read_all_chat_mentions or reactions.

**Acceptance.** Separate navigation from clearing. Empty results must not mark unrelated items read.

### NV-019 · Delayed unread jump can target a different chat — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:5524-5532`

Start an unread lookup in A, switch to B before completion. The callback carries only a message ID.

**Acceptance.** Check chat, topic and generation when the callback executes. B must retain focus.

### NV-020 · Delayed reply jump can focus and speak different messages — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:4462-4486`

Prepend history or change chats between CallAfter and selection. The stored index and object can diverge.

**Acceptance.** Resolve stable IDs at dispatch and cancel delayed speech if focus changes. Test a prepend and a chat switch.

### NV-021 · Unloaded notification scopes can be unmuted with previews enabled — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/settings_dialog.py:228-240,489-494,677-693`

Fail one scope fetch then change another. Apply sends all scopes including initialized defaults.

**Acceptance.** Track dirty loaded scopes and preserve remote previews. Test a failed private scope.

### NV-022 · Late unblock callback can remove a different visible row — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/settings_dialog.py:652-664`

Remove the target before completion. The fallback deletes whatever now occupies the old index.

**Acceptance.** Use sender identity only. Refresh if missing and never remove a different row.

### NV-023 · Numeric API ID validation accepts an invalid integer — [COMPLETE]

P2 · Offline probe · `src/linuxgram/ui/login_frame.py:319-329`

Paste ² and a nonempty hash. isdigit passes but int raises after Next is disabled.

**Acceptance.** Validate a bounded positive decimal and catch conversion errors. Restore focus and enable retry.

### NV-024 · Phone formatting leaves punctuation in the request — [COMPLETE]

P2 · Offline probe · `src/linuxgram/ui/login_frame.py:310-317`

With India selected the probe converted (123) 456-7890 to +91(123)4567890.

**Acceptance.** Normalize supported punctuation and reject invalid input locally. Verify an international paste retains one country prefix.

### NV-025 · An invalid quiz answer silently changes poll type — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/poll_dialog.py:78-97`

Create two options and select correct option 10. correct_id stays None, which selects a regular poll.

**Acceptance.** Require an existing answer for quizzes and focus the invalid field. Test after repairing the signature.

### NV-026 · Poll answers after the tenth are silently discarded — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/poll_dialog.py:78-97`

Enter eleven options. The request slices opts to ten.

**Acceptance.** Show the supported limit before submitting. Never silently drop an answer.

### NV-027 · Voting, retracting and stopping close before acknowledgement — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/poll_dialog.py:197-210`

Reject each request. The returned future is discarded and the dialog closes.

**Acceptance.** Handle completion and expose failure with retry. Keep the vote selection on failure.

### NV-028 · Submitting an empty vote gives no feedback — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/poll_dialog.py:197-201`

Uncheck all options then activate Vote. The handler returns silently.

**Acceptance.** Disable Vote or explain that a choice is required and return focus to the options.

### NV-029 · Stale sticker results remain actionable while typing — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/sticker_dialog.py:82-122`

Change query A to B and complete A during the 250 ms delay. Generation advances only when the timer fires.

**Acceptance.** Invalidate immediately on edit and disallow stale sends. Test reversed response order.

### NV-030 · A failed sticker search leaves previous results unexplained — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/sticker_dialog.py:110-117`

Fail B after a successful A. The exception is swallowed.

**Acceptance.** Mark the failed query and allow retry without offering stale matches as current.

### NV-031 · Topic load failures resemble an empty forum — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/topics_panel.py:66-71`

Reject get_forum_topics. No failure state is rendered.

**Acceptance.** Show an error and Retry and preserve the last valid list.

### NV-032 · Topic reload resets selection to row one — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/topics_panel.py:80-97`

Pin or close a later topic and refresh. Selection always returns to zero.

**Acceptance.** Restore by topic ID even after sorting. After delete select the nearest survivor.

### NV-033 · Topic management failures have no reliable UI response — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/topics_panel.py:118-164`

Deny create, close, pin and delete. Pin explicitly discards the error and the others return unobserved futures.

**Acceptance.** Use a common result handler with action-specific errors. Verify all four denials.

### NV-034 · Only the first forum topic page is reachable — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/topics_panel.py:66-71`

Open 51 topics. services/chat_service.py:306-321 uses zero offsets and a default limit of 50.

**Acceptance.** Expose continuation and avoid duplicate boundary entries. Reach topic 51 with the keyboard.

### NV-035 · Missing thread ID silently opens the root or disables actions — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/topics_panel.py:109,127,140,157`

Feed info containing only forum_topic_id. Opening uses zero and mutation handlers skip. Confirm actual installed response shape first.

**Acceptance.** Normalize supported ID fields at the service boundary and reject unknown shapes explicitly.

### NV-036 · Topic typing notifications lose destination context — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:2646`

Type in a forum. services/chat_service.py:76 sends a null topic.

**Acceptance.** Pass the active topic and verify the parent chat path still works.

### NV-037 · In-chat search stops after one page — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:5498-5515`

Match 51 messages. services/message_service.py:615-638 defaults to 50 and drops the continuation.

**Acceptance.** Preserve the search cursor and offer more results without losing the current selection.

### NV-038 · Chat search errors and empty results are speech-only — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:5498-5515`

Disable application announcements and simulate zero matches or failure.

**Acceptance.** Show a persistent result status with retry and a distinct empty state.

### NV-039 · Older searches can open after newer ones — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:5498-5508`

Submit two queries in the same chat. The callback checks chat ID only.

**Acceptance.** Invalidate prior queries on a new search. Only the newest response should open a dialog.

### NV-040 · Global search hides partial failures — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/main_frame.py:1115-1157`

Fail local chats, contacts or public search independently. Each exception is ignored and a total is still reported.

**Acceptance.** Identify unavailable sources once and retain successful results. Retry just the failed sources.

### NV-041 · A slow contact search delays message matches — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/main_frame.py:1083-1094,1115-1157`

Delay contacts while message search is fast. All results waits for sequential lookups.

**Acceptance.** Run independent lookups concurrently with bounded cancellation and preserve deterministic order.

### NV-042 · Escape can close the conversation instead of dismissing suggestions — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/main_frame.py:539-547`

Open autocomplete and press Escape. The frame hook handles it before the input key path at chat_panel.py:2942.

**Acceptance.** Give the active popup first refusal. First Escape closes suggestions and preserves the draft.

### NV-043 · Shift+Tab can insert a suggestion — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:2907-2915`

Focus the suggestion list and press Shift+Tab. The list handler accepts any Tab modifier.

**Acceptance.** Only unmodified Tab accepts. Shift+Tab must leave the list without changing text.

### NV-044 · Pane navigation can target a hidden message list — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/main_frame.py:474-483,521-524`

Open a join-only view and press F6 or shrink the window. Both paths focus the message list directly.

**Acceptance.** Reuse the conversation open-focus resolver. Test join, read-only and writable chats.

### NV-045 · Storage and proxy loads fail together — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:460-482`

Make the proxy fetch fail after storage succeeds. The single callback never publishes the storage result.

**Acceptance.** Load independently and verify either section remains usable if the other fails.

### NV-046 · Remote settings failures are indistinguishable from empty account data — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:460-494`

Simulate denied session or blocked-sender queries. The handlers silently pass.

**Acceptance.** Give each category loading, empty, failed and retry states. Avoid implying there are no other sessions.

### NV-047 · A failed username change hides a successful profile update — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:514-522`

Allow name and bio then reject username. The status describes only a failed update.

**Acceptance.** Report partial success, reload saved values and retry only the username.

### NV-048 · Batch errors omit which settings succeeded — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:554-562,688-699`

Reject one scope or privacy key and allow the rest. Only exception text is collected.

**Acceptance.** Include the affected label, successful count and a retry for failed changes only.

### NV-049 · Blocked list omits non-user senders and later pages — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:621-637`

Inspect the user-only filter and services/settings_service.py:402-411 first 50 rows.

**Acceptance.** Display supported chat senders and request subsequent pages. Verify a mixed list with 51 entries.

### NV-050 · Session refresh can fail after a success status — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:596-619`

Terminate other sessions successfully then fail refresh. The refresh discards the exception.

**Acceptance.** Distinguish operation success from a stale list. Offer refresh without repeating termination.

### NV-051 · Partial permissions save is reported as a total failure — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/group_manage_dialog.py:925-935`

Let permissions succeed and reject slow mode.

**Acceptance.** Show which operation failed and refresh applied settings before retry.

### NV-052 · Contacts load failures look like an empty address book — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/contacts_dialog.py:104-109`

Reject get_contacts at open.

**Acceptance.** Show an accessible load error with a retry that restores filter focus.

### NV-053 · Forward picker silently omits contacts on fetch failure — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/forward_dialog.py:111-129`

Open forwarding with chats cached and contacts unavailable.

**Acceptance.** Label results as incomplete. Preserve checked targets on retry.

### NV-054 · Saved GIF load errors are invisible — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/gif_dialog.py:54-69`

Reject the saved animation request.

**Acceptance.** Give a retry action and distinguish a genuinely empty collection.

### NV-055 · GIF send failure loses the selected animation — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/gif_dialog.py:79-93`

Reject send_animation. The dialog closes without inspecting the future.

**Acceptance.** Handle the result and retain the selection for retry.

### NV-056 · Shared media pagination silently stops on error — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/profile_dialog.py:181-203`

Reject the second page of a media search.

**Acceptance.** Keep existing results and expose retry at the same cursor.

### NV-057 · A second media page request can reuse an old cursor — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/profile_dialog.py:181-226`

Complete a fetch but delay its UI callback. _loading is cleared before rows are appended.

**Acceptance.** Keep the request pending until the callback commits the page. Verify one request per boundary.

### NV-058 · Profile details silently disappear when full info fails — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/profile_dialog.py:876-896,925-931,952-959`

Open a user, basic group and supergroup with rejected full-info requests.

**Acceptance.** Retain cached basics and expose a details-unavailable message and retry.

### NV-059 · The persistent call bar tracks only private calls — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/call_bar.py:104-129`

Compare a group-only session with a private one. main_frame.py:489-503 ignores the group ID.

**Acceptance.** Add a group target and distinct Leave versus End for everyone actions. Verify participant and host roles.

### NV-060 · Untitled playback can inherit the previous title — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/media_bar.py:167-196`

Play a named item, stop, then emit a playing event with a different ID and empty title. The title is only replaced for truthy values.

**Acceptance.** On a new track clear the old title and supply a neutral fallback. Preserve the title for same-track updates.

### NV-061 · Unknown duration leaves stale seek percentage — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/media_bar.py:154-165`

Move from a half-played file to a zero-duration source. The slider only updates for positive durations.

**Acceptance.** Reset and disable seeking when duration is unknown. Re-enable after metadata arrives.

### NV-062 · Playback speed name omits the changing value — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/media_bar.py:99,148-150,169`

The fixed accessible name is Playback speed while the visual button label changes.

**Acceptance.** Verify with Orca. Include the speed in the name once per change, not per timer tick.

### NV-063 · Mute state may be ambiguous in speech — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/call_bar.py:58,135-157`

Toggle mute. A fixed accessible name coexists with changing Mute and Unmute labels.

**Acceptance.** Expose an actual toggle state or an updated action name. Check both states on the accessibility bus.

### NV-064 · Call timer repeats layout and button updates — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/call_bar.py:135-162`

Leave a ready call running with focus on mute. Every refresh reapplies button labels and layout.

**Acceptance.** Cache control state. During steady calls only duration should change, without new focus events.

### NV-065 · Range selection invalidates every message — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/integrated.py:458-464`

Select a short range in a large history. All cached labels are discarded and every row receives RowChanged.

**Acceptance.** Diff old and new selected IDs. Count notifications and verify unchanged rows stay quiet.

### NV-066 · Recent searches inherit the current filter — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/integrated.py:258-270`

Open a previous text search while Files is selected. History only stores text.

**Acceptance.** Restore the original category or explicitly reset to All results and announce it.

### NV-067 · Reopening a search closes the conversation in wide mode — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/integrated.py:266-270`

Compare Ctrl+K with Recent searches. The latter calls _show_chat_list whenever a conversation is open.

**Acceptance.** Reuse the shared search entry path. Preserve the open conversation when both panes fit.

### NV-068 · Scheduled queue restores by index after reorder — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/schedule_dialog.py:123-173`

Reschedule the second item so it moves. The old index now identifies a different message.

**Acceptance.** Restore by message ID and use a nearby index only if removed. Check focus before the next delete.

### NV-069 · A successful send or delete can be reported like a failed refresh — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/schedule_dialog.py:149-167`

Allow the mutation then reject the queue read.

**Acceptance.** Track acknowledgement separately and offer a read-only retry. Never repeat an acknowledged mutation.

### NV-070 · New 2FA password has no confirmation step — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:564-575`

Enter a typo in the only new password field. It is immediately submitted.

**Acceptance.** Collect a second masked entry and reject mismatch before any request.

### NV-071 · Live messages are admitted by chat ID alone — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:2474-2498`

Open topic A at the newest end, inject a message from topic B in the same forum. It can enter the list and change the reply keyboard.

**Acceptance.** Check topic identity before append, pending counts or keyboard changes. Test both incoming and outgoing.

### NV-072 · Remote drafts can replace unrelated topic text — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:2610-2622`

core/events.py:247 carries only chat and text. Deliver a second topic draft while idle.

**Acceptance.** Propagate the topic and version. Do not overwrite newer local input or a different topic.

### NV-073 · Delayed contact loading can change the forward recipient — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/forward_dialog.py:131-150,167-175`

Highlight a later recipient without checking it. Finish contact loading immediately before Send. Rebuild selects zero and Send implicitly checks that row.

**Acceptance.** Preserve highlight by ID and require an explicit recipient, especially after a rebuild. Test with mock recipients.

### NV-074 · Filtering can conceal the only forward destination — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/forward_dialog.py:137-178`

Check A, filter to B and press Send without checking B. The checked set still contains A and the status shows only a count.

**Acceptance.** Expose a review of hidden targets with names before sending. Test hidden and visible selections together.

### NV-075 · A partial forward reports a success count without the failures — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:4697-4743`

Allow one target and reject the next. The loop discards the exception.

**Acceptance.** Show sent and failed destinations privately and offer retry only for failures.

### NV-076 · Forwarding clears the source selection before it succeeds — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:4697-4709`

Reject every destination and inspect the marked IDs.

**Acceptance.** Keep selection until at least one acknowledgement. Restore it on total failure.

### NV-077 · Previously forwarded rows can still say Selected — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:518-524,3695,4699`

Cache a marked message label and complete forwarding. Clearing the ID set does not invalidate its text cache.

**Acceptance.** Refresh only changed labels on clear. Re-read the previous selection without reopening the chat.

### NV-078 · Delete feedback precedes the server result — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:4888-4893`

Reject a deletion. The handler clears selection and plays the delete earcon without observing the future.

**Acceptance.** On failure retain the selection and display an actionable error. Play confirmation only on success.

### NV-079 · Failed inline sends lose the query — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:3317-3328`

Reject an inline send after it clears the composer. The result is unobserved.

**Acceptance.** Keep a recoverable draft. Restore only if the same composer remains empty.

### NV-080 · Delayed comments can take over another conversation — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:3473-3481`

Open comments in A then switch to B before get_message_thread completes.

**Acceptance.** Require the original request still to be current before auto-navigation.

### NV-081 · End can move selection in an unrelated search or folder — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/main_frame.py:1206-1216`

Request End and switch folders before load_all_chats completes. The callback selects the last current row.

**Acceptance.** Verify the folder, search generation and view lifetime and apply refreshed rows before selecting.

### NV-082 · Loading the final chat fails silently — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/main_frame.py:1206-1211`

Reject load_all_chats after End.

**Acceptance.** Announce failure and retain the original selection with a retry path.

### NV-083 · Deleting the active folder can leave the label and data inconsistent — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/main_frame.py:667-695`

Remove the selected custom folder remotely. The choice falls back to index zero without updating the internal folder ID.

**Acceptance.** Switch state and contents to All Chats in one operation and announce the fallback.

### NV-084 · Changing delivery time overwrites the silent flag — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/schedule_dialog.py:68-76`

Enable silent delivery then change from one future preset to another. The handler sets silent to false.

**Acceptance.** Track explicit intent independently of scheduling. Test every preset transition.

### NV-085 · Ctrl+K documentation omits the composer exception — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/shortcut_help.py:6`

Press Ctrl+K in the editor. main_frame.py:551-559 reserves it for inserting a link.

**Acceptance.** Describe context and advertise Ctrl+F as global from the composer.

### NV-086 · Search inside a topic is not scoped to that topic — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:5498-5502`

Search for text unique to a sibling topic. services/message_service.py:615-638 sends no topic filter.

**Acceptance.** Offer current topic versus entire group and announce the active scope.

### NV-087 · Delayed forced speech can duplicate native navigation — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:4482-4487`

Jump to a reply and immediately arrow away. A 40 ms timer still publishes the old message.

**Acceptance.** Cancel stale utterances. Record native and app speech separately and require one current announcement.

### NV-088 · Late profile loading may overwrite an edit — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/settings_dialog.py:496-513`

Start editing before the remote response. Check field values when _apply_profile runs.

**Acceptance.** Disable editing until load or guard dirty fields. Verify a late response preserves user text.

### NV-089 · Blank first name makes Save appear broken — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/settings_dialog.py:506-513`

Clear first name and activate Save. The handler exits without feedback.

**Acceptance.** Return focus to first name, explain the requirement and retain other edits.

### NV-090 · Slash-prefixed text is silently truncated — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:5245-5247`

Send /note plan — keep this. The split removes everything after the separator regardless of suggestion provenance.

**Acceptance.** Strip descriptions only when accepting a known command suggestion. Assert the manually typed request is exact.

### NV-091 · Leading whitespace is discarded before sending — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:5245`

Enter indented plain text with four leading spaces. strip removes the indent.

**Acceptance.** Validate with a trimmed copy while preserving intended content in the request and retry draft.

### NV-092 · Mention can tag the wrong occurrence — [COMPLETE]

P1 · Offline probe · `src/linuxgram/ui/chat_panel.py:175-202`

Type Ann met Ann and select only the second Ann via autocomplete. The probe locates the first name.

**Acceptance.** Track inserted ranges through edits and UTF-16 conversion. Assert offset 8 for the second Ann.

### NV-093 · An edited mention can match inside an ordinary word — [COMPLETE]

P1 · Offline probe · `src/linuxgram/ui/chat_panel.py:184-196`

Replace a tracked Ann with Annual. The substring probe still returns a user mention.

**Acceptance.** Invalidate tags when the original span is edited. Ordinary words must not notify anyone.

### NV-094 · A single tracked mention can recur in later chunks — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:5394-5397,5449-5463`

Compose a long message containing the same name twice in different chunks. remaining_mentions is reused without consuming ranges.

**Acceptance.** Partition entities by absolute offsets. Exactly one user entity should reach the gateway.

### NV-095 · Retry can duplicate an already sent subchunk — [COMPLETE]

P1 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:5411-5429,5463-5468`

Force MESSAGE_TOO_LONG then succeed on the first recursive half and fail the second. Outer sent_count only advances after the whole call returns.

**Acceptance.** Propagate partial acknowledgements from recursion. Retry must contain only the unsent suffix.

### NV-096 · Failed text is lost when another draft is being typed — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:5310-5333`

Start a send, type the next message and fail the first future. The optimistic row is removed and restoration requires an empty input.

**Acceptance.** Keep a separate failed item and retry action without replacing the new draft.

### NV-097 · Switching chats can hide a failed send entirely — [COMPLETE]

P1 · Source finding · `src/linuxgram/ui/chat_panel.py:5310-5333`

Switch chats before a send future raises. The error display is inside the same-chat condition.

**Acceptance.** Retain the failed item by original chat and topic, provide a private status and allow retry on return.

### NV-098 · Cancelled send leaves an optimistic row unresolved — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/chat_panel.py:5310-5314`

Cancel a future with an outstanding temporary row. The early return performs no cleanup.

**Acceptance.** Handle cancellation while the panel is alive. Clear pending status and retain recoverable input.

### NV-099 · Formatting errors silently fall back to plain message text — [COMPLETE]

P2 · Needs reproduction · `src/linuxgram/ui/chat_panel.py:5368-5375`

Reject the Markdown parse for intended spoiler formatting. Raw content continues to send.

**Acceptance.** Make fallback apparent before sending sensitive formatted text. Allow edit or explicit plain send.

### NV-100 · Reschedule offers a Now option it always rejects — [COMPLETE]

P2 · Source finding · `src/linuxgram/ui/schedule_dialog.py:35-37,77-94`

Open editing mode and choose Now. Timestamp becomes zero and the future-only validation rejects it.

**Acceptance.** Hide Now in edit mode or route to the confirmed Send now action. Verify all visible choices can succeed.

## Unigram parity candidates

Each entry is a code comparison lead. The operation name is the search key. For acceptance checks and suggested LinuxGram modules use Parity.csv.

### Access • services/auth_service.py and ui/settings_dialog.py

- UG-001 · Accept oauth request · `acceptOauthRequest` · `Views/Popups/OAuthPopup.xaml.cs:223`
- UG-002 · Cancel password reset · `cancelPasswordReset` · `Views/Settings/Password/SettingsPasswordConfirmPopup.xaml.cs:93`
- UG-003 · Cancel recovery email address verification · `cancelRecoveryEmailAddressVerification` · `Views/Settings/Password/SettingsPasswordEmailCodePopup.xaml.cs:90`
- UG-004 · Check login email address code · `checkLoginEmailAddressCode` · `Views/Settings/LoginEmail/SettingsLoginEmailCodePopup.xaml.cs:48`
- UG-005 · Check oauth request match code · `checkOauthRequestMatchCode` · `Views/Popups/OAuthMatchCodePopup.xaml.cs:106`
- UG-006 · Check recovery email address code · `checkRecoveryEmailAddressCode` · `Views/Settings/Password/SettingsPasswordEmailCodePopup.xaml.cs:128`
- UG-007 · Get oauth link info · `getOauthLinkInfo` · `Views/Popups/OAuthPopup.xaml.cs:310`
- UG-008 · Get phone number info sync · `getPhoneNumberInfoSync` · `Controls/ProfileHeader.xaml.cs:1243`
- UG-009 · Get recovery email address · `getRecoveryEmailAddress` · `Views/Settings/Password/SettingsPasswordConfirmPopup.xaml.cs:135`
- UG-010 · Resend recovery email address code · `resendRecoveryEmailAddressCode` · `Views/Settings/Password/SettingsPasswordEmailCodePopup.xaml.cs:201`
- UG-011 · Set login email address · `setLoginEmailAddress` · `Views/Settings/LoginEmail/SettingsLoginEmailAddressPopup.xaml.cs:55`

### Bots and business • ui/integrated.py and ui/bot_keyboard_dialog.py

- UG-012 · Close web app · `closeWebApp` · `Views/Host/WebAppWindow.xaml.cs:286`
- UG-013 · Get owned bots · `getOwnedBots` · `Views/Stars/Popups/ConnectedAffiliateProgramPopup.xaml.cs:90`
- UG-014 · Get prepared inline message · `getPreparedInlineMessage` · `Views/Host/WebAppWindow.xaml.cs:884`
- UG-015 · Get web app placeholder · `getWebAppPlaceholder` · `Views/Host/WebAppWindow.xaml.cs:144`
- UG-016 · Remove business connected bot from chat · `removeBusinessConnectedBotFromChat` · `Controls/Chats/ChatConnectedBotHeader.xaml.cs:118`
- UG-017 · Reorder quick reply shortcuts · `reorderQuickReplyShortcuts` · `Views/Business/BusinessRepliesPage.xaml.cs:107`
- UG-018 · Send quick reply shortcut messages · `sendQuickReplyShortcutMessages` · `Controls/Chats/ComposerController.cs:1091`
- UG-019 · Send web app custom request · `sendWebAppCustomRequest` · `Views/Host/WebAppWindow.xaml.cs:1055`
- UG-020 · Send web app data · `sendWebAppData` · `Views/Host/WebAppWindow.xaml.cs:2079`
- UG-021 · Toggle bot is added to attachment menu · `toggleBotIsAddedToAttachmentMenu` · `Views/Host/WebAppWindow.xaml.cs:2330`
- UG-022 · Toggle business connected bot chat is paused · `toggleBusinessConnectedBotChatIsPaused` · `Controls/Chats/ChatConnectedBotHeader.xaml.cs:136`

### Calls • media/call_service.py and ui/group_call_dialog.py

- UG-023 · Delete group call messages by sender · `deleteGroupCallMessagesBySender` · `Controls/Stories/StoryContent.xaml.cs:2535`
- UG-024 · End group call recording · `endGroupCallRecording` · `Views/Calls/GroupCallWindow.xaml.cs:1609`
- UG-025 · Get video chat rtmp url · `getVideoChatRtmpUrl` · `Views/Calls/Popups/VideoChatStreamsPopup.xaml.cs:47`
- UG-026 · Replace video chat rtmp url · `replaceVideoChatRtmpUrl` · `Views/Calls/Popups/VideoChatStreamsPopup.xaml.cs:98`
- UG-027 · Revoke group call invite link · `revokeGroupCallInviteLink` · `Views/Calls/Popups/ShareGroupCallPopup.xaml.cs:87`
- UG-028 · Set group call participant volume level · `setGroupCallParticipantVolumeLevel` · `Views/Calls/GroupCallWindow.xaml.cs:2409`
- UG-029 · Set video chat title · `setVideoChatTitle` · `Views/Calls/GroupCallWindow.xaml.cs:1581`
- UG-030 · Start group call recording · `startGroupCallRecording` · `Views/Calls/GroupCallWindow.xaml.cs:1593`
- UG-031 · Start scheduled video chat · `startScheduledVideoChat` · `Views/Calls/GroupCallWindow.xaml.cs:1046`
- UG-032 · Toggle group call are messages allowed · `toggleGroupCallAreMessagesAllowed` · `Views/Calls/GroupCallWindow.xaml.cs:1563`
- UG-033 · Toggle group call participant is hand raised · `toggleGroupCallParticipantIsHandRaised` · `Views/Calls/GroupCallWindow.xaml.cs:1077`
- UG-034 · Toggle group call participant is muted · `toggleGroupCallParticipantIsMuted` · `Views/Calls/GroupCallWindow.xaml.cs:2413`
- UG-035 · Toggle video chat enabled start notification · `toggleVideoChatEnabledStartNotification` · `Views/Calls/GroupCallWindow.xaml.cs:1050`
- UG-036 · Toggle video chat mute new participants · `toggleVideoChatMuteNewParticipants` · `Views/Calls/GroupCallWindow.xaml.cs:1400`

### Chats and sharing • services/chat_service.py and ui/main_frame.py

- UG-037 · Create chat subscription invite link · `createChatSubscriptionInviteLink` · `Views/Chats/Popups/ChatInviteLinkPopup.xaml.cs:160`
- UG-038 · Create secret chat · `createSecretChat` · `Views/MainPage.xaml.cs:632`
- UG-039 · Edit chat invite link · `editChatInviteLink` · `Views/Chats/Popups/ChatInviteLinkPopup.xaml.cs:152`
- UG-040 · Edit chat subscription invite link · `editChatSubscriptionInviteLink` · `Views/Chats/Popups/ChatInviteLinkPopup.xaml.cs:148`
- UG-041 · Get chat invite link members · `getChatInviteLinkMembers` · `Views/Chats/Popups/ChatInviteLinkInfoPopup.xaml.cs:141`
- UG-042 · Get chat join requests · `getChatJoinRequests` · `Controls/Chats/ChatJoinRequestsHeader.xaml.cs:56`
- UG-043 · Get chat lists to add chat · `getChatListsToAddChat` · `Views/MainPage.xaml.cs:4057`
- UG-044 · Get chat member · `getChatMember` · `Controls/Messages/MessageBubble.xaml.cs:1410`
- UG-045 · Get community full info · `getCommunityFullInfo` · `Controls/ChatCommunityPanel.xaml.cs:75`
- UG-046 · Get community member chats · `getCommunityMemberChats` · `Views/Popups/DeleteMessagesPopup.xaml.cs:364`
- UG-047 · Get countries · `getCountries` · `Views/Popups/ChooseCountriesPopup.xaml.cs:44`
- UG-048 · Get created public chats · `getCreatedPublicChats` · `Views/Premium/Popups/LimitReachedPopup.xaml.cs:223`
- UG-049 · Get forum topic link · `getForumTopicLink` · `Controls/ProfileHeader.xaml.cs:1570`
- UG-050 · Get inactive supergroup chats · `getInactiveSupergroupChats` · `Views/Premium/Popups/LimitReachedPopup.xaml.cs:248`
- UG-051 · Get internal link · `getInternalLink` · `Views/Calls/Popups/ShareGroupCallPopup.xaml.cs:70`
- UG-052 · Get internal link type · `getInternalLinkType` · `Views/Popups/ProxyPopup.xaml.cs:175`
- UG-053 · Get joined communities · `getJoinedCommunities` · `Views/Popups/CommunityAddPopup.xaml.cs:57`
- UG-054 · Get user link · `getUserLink` · `Views/Popups/QrCodePopup.xaml.cs:540`
- UG-055 · Get web page instant view · `getWebPageInstantView` · `Controls/Messages/Content/WebPageContent.xaml.cs:781`
- UG-056 · Get widget query answer · `getWidgetQueryAnswer` · `Views/Wallet/Popups/WalletRequestPopup.xaml.cs:377`
- UG-057 · Hide suggested action · `hideSuggestedAction` · `Views/ChatView.ChecksHint.cs:115`
- UG-058 · Report chat · `reportChat` · `Views/Popups/ReportChatPopup.xaml.cs:67`
- UG-059 · Search chat members · `searchChatMembers` · `Controls/Chats/AutocompleteCollection.cs:114`
- UG-060 · Set chat member tag · `setChatMemberTag` · `Views/Popups/MemberTagEditPopup.xaml.cs:64`
- UG-061 · Set community member administrator rights · `setCommunityMemberAdministratorRights` · `Views/Popups/CommunityEditAdministratorPopup.xaml.cs:134`

### Conversation • ui/chat_panel.py and services/message_service.py

- UG-062 · Add text composition style · `addTextCompositionStyle` · `Views/Popups/TextStylePreviewPopup.xaml.cs:107`
- UG-063 · Cancel preliminary upload file · `cancelPreliminaryUploadFile` · `Controls/Messages/Content/AnimationContent.xaml.cs:332`
- UG-064 · Create text composition style · `createTextCompositionStyle` · `Views/Popups/TextStylePopup.xaml.cs:104`
- UG-065 · Delete text composition style · `deleteTextCompositionStyle` · `Views/Popups/TextEditorPopup.xaml.cs:421`
- UG-066 · Edit text composition style · `editTextCompositionStyle` · `Views/Popups/TextStylePopup.xaml.cs:100`
- UG-067 · Get chat available message senders · `getChatAvailableMessageSenders` · `Views/ChatView.xaml.cs:8127`
- UG-068 · Get chat message calendar · `getChatMessageCalendar` · `Views/Popups/CalendarPopup.xaml.cs:92`
- UG-069 · Get full rich message · `getFullRichMessage` · `Controls/Messages/Content/InstantContent.xaml.cs:394`
- UG-070 · Get link preview · `getLinkPreview` · `Views/ChatView.xaml.cs:2523`
- UG-071 · Get map thumbnail file · `getMapThumbnailFile` · `Controls/ImageView.cs:505`
- UG-072 · Get message properties · `getMessageProperties` · `Controls/Cells/SharedFileCell.xaml.cs:268`
- UG-073 · Get message read date · `getMessageReadDate` · `Views/ChatView.xaml.cs:4970`
- UG-074 · Get poll option properties · `getPollOptionProperties` · `Views/ChatView.xaml.cs:3755`
- UG-075 · Get poll voters · `getPollVoters` · `Views/Popups/PollResultsPopup.xaml.cs:143`
- UG-076 · Get remote file · `getRemoteFile` · `Controls/PaintEntityLayer.xaml.cs:3840`
- UG-077 · Get text composition style example · `getTextCompositionStyleExample` · `Views/Popups/TextStylePreviewPopup.xaml.cs:80`
- UG-078 · Mark checklist tasks as done · `markChecklistTasksAsDone` · `Controls/Messages/Content/ChecklistContent.xaml.cs:248`
- UG-079 · Open message content · `openMessageContent` · `Controls/Gallery/GalleryContent.xaml.cs:79`
- UG-080 · Remove text composition style · `removeTextCompositionStyle` · `Views/Popups/TextEditorPopup.xaml.cs:426`
- UG-081 · Report chat sponsored message · `reportChatSponsoredMessage` · `Views/Popups/ReportAdsPopup.xaml.cs:40`
- UG-082 · Send ephemeral message · `sendEphemeralMessage` · `Views/Host/RichTextWindow.xaml.cs:2141`
- UG-083 · Set chat text composition parameters · `setChatTextCompositionParameters` · `Views/ChatView.xaml.cs:3342`
- UG-084 · Set saved messages tag label · `setSavedMessagesTagLabel` · `Controls/Messages/ReactionAsTagButton.cs:186`
- UG-085 · Toggle download is paused · `toggleDownloadIsPaused` · `Controls/Cells/SharedFileCell.xaml.cs:236`
- UG-086 · Translate message rich message · `translateMessageRichMessage` · `Views/Popups/TranslatePopup.xaml.cs:151`

### Discovery • ui/main_frame.py and ui/folder_dialog.py

- UG-087 · Add recently found chat · `addRecentlyFoundChat` · `Views/MainPage.xaml.cs:2568`
- UG-088 · Get archive chat list settings · `getArchiveChatListSettings` · `Views/Settings/Popups/SettingsArchivePopup.xaml.cs:54`
- UG-089 · Get chat folder default icon name · `getChatFolderDefaultIconName` · `Controls/Media/Icons.cs:644`
- UG-090 · Get top chats · `getTopChats` · `Controls/Chats/AutocompleteCollection.cs:70`
- UG-091 · Remove recent hashtag · `removeRecentHashtag` · `Views/ChatView.xaml.cs:5820`
- UG-092 · Reorder chat folders · `reorderChatFolders` · `Views/Folders/FoldersPage.xaml.cs:253`
- UG-093 · Search hashtags · `searchHashtags` · `Controls/Chats/AutocompleteCollection.cs:261`
- UG-094 · Search recently found chats · `searchRecentlyFoundChats` · `Controls/LandingTips.xaml.cs:561`
- UG-095 · Set archive chat list settings · `setArchiveChatListSettings` · `Views/Settings/Popups/SettingsArchivePopup.xaml.cs:69`
- UG-096 · Set pinned chats · `setPinnedChats` · `Views/MainPage.xaml.cs:4910`

### Entitlements • ui/profile_dialog.py • verify product scope first

- UG-097 · Apply premium gift code · `applyPremiumGiftCode` · `Views/Premium/Popups/PromoPopup.xaml.cs:589`
- UG-098 · Buy gift upgrade · `buyGiftUpgrade` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1312`
- UG-099 · Check wallet bot balance · `checkWalletBotBalance` · `Views/Wallet/WalletWindow.xaml.cs:353`
- UG-100 · Create on ramp payment session · `createOnRampPaymentSession` · `Views/Wallet/Popups/WalletSharePopup.xaml.cs:290`
- UG-101 · Create ton connect session · `createTonConnectSession` · `Views/Wallet/Popups/WalletConnectPopup.xaml.cs:115`
- UG-102 · Create user ton wallet · `createUserTonWallet` · `Views/Wallet/Popups/WalletSendPopup.xaml.cs:259`
- UG-103 · Delete gift · `deleteGift` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2070`
- UG-104 · Get address ton wallet · `getAddressTonWallet` · `Views/Wallet/Popups/WalletSendPopup.xaml.cs:200`
- UG-105 · Get available gifts · `getAvailableGifts` · `Views/Premium/Popups/GiftPopup.xaml.cs:238`
- UG-106 · Get chat available paid message reaction senders · `getChatAvailablePaidMessageReactionSenders` · `Views/Stars/Popups/ReactPopup.xaml.cs:256`
- UG-107 · Get chat boost features · `getChatBoostFeatures` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2858`
- UG-108 · Get chat boost status · `getChatBoostStatus` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2859`
- UG-109 · Get connected affiliate program · `getConnectedAffiliateProgram` · `Views/Stars/Popups/ConnectedAffiliateProgramPopup.xaml.cs:165`
- UG-110 · Get gift chat themes · `getGiftChatThemes` · `Controls/Chats/ChatThemeDrawer.xaml.cs:115`
- UG-111 · Get gift upgrade preview · `getGiftUpgradePreview` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1902`
- UG-112 · Get gifts for crafting · `getGiftsForCrafting` · `Views/Gifts/Popups/GiftCraftChoosePopup.xaml.cs:54`
- UG-113 · Get on ramp provider base currencies · `getOnRampProviderBaseCurrencies` · `Views/Wallet/Popups/WalletSharePopup.xaml.cs:339`
- UG-114 · Get on ramp providers · `getOnRampProviders` · `Views/Wallet/Popups/WalletSharePopup.xaml.cs:275`
- UG-115 · Get paid message revenue · `getPaidMessageRevenue` · `Controls/Chats/ChatAccountInfoHeader.xaml.cs:204`
- UG-116 · Get premium gift payment options · `getPremiumGiftPaymentOptions` · `Views/Premium/Popups/GiftPopup.xaml.cs:192`
- UG-117 · Get premium limit · `getPremiumLimit` · `Views/Popups/SendFilesPopup.xaml.cs:843`
- UG-118 · Get received gift · `getReceivedGift` · `Views/Gifts/Popups/GiftCraftPopup.xaml.cs:1340`
- UG-119 · Get received gifts · `getReceivedGifts` · `Views/Popups/QrCodePopup.xaml.cs:1371`
- UG-120 · Get stake dice state · `getStakeDiceState` · `Controls/Messages/Content/StakeDiceContent.xaml.cs:154`
- UG-121 · Get ton wallet card background gift collection names · `getTonWalletCardBackgroundGiftCollectionNames` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2459`
- UG-122 · Get ton wallet stake transaction · `getTonWalletStakeTransaction` · `Views/Wallet/Popups/WalletStakeAmountPopup.xaml.cs:403`
- UG-123 · Get ton wallet unstake transaction · `getTonWalletUnstakeTransaction` · `Views/Wallet/Popups/WalletStakeAmountPopup.xaml.cs:402`
- UG-124 · Get upgraded gift value info · `getUpgradedGiftValueInfo` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1885`
- UG-125 · Get upgraded gift variants · `getUpgradedGiftVariants` · `Views/Gifts/Popups/GiftCraftPopup.xaml.cs:135`
- UG-126 · Get user ton wallet addresses · `getUserTonWalletAddresses` · `Views/Wallet/Popups/WalletSendPopup.xaml.cs:204`
- UG-127 · Search gifts for resale · `searchGiftsForResale` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1138`
- UG-128 · Send gift · `sendGift` · `Views/Stars/Popups/SendGiftPopup.xaml.cs:458`
- UG-129 · Send gift purchase offer · `sendGiftPurchaseOffer` · `Views/Stars/Popups/GiftOfferPopup.xaml.cs:313`
- UG-130 · Send resold gift · `sendResoldGift` · `Views/Popups/TransferGiftPopup.xaml.cs:216`
- UG-131 · Set gift resale price · `setGiftResalePrice` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2184`
- UG-132 · Set paid message reaction type · `setPaidMessageReactionType` · `Controls/Messages/EmojiMenuFlyout.xaml.cs:686`
- UG-133 · Toggle gift is saved · `toggleGiftIsSaved` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1481`
- UG-134 · Transfer gift · `transferGift` · `Views/Popups/TransferGiftPopup.xaml.cs:353`
- UG-135 · Upgrade gift · `upgradeGift` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:1308`
- UG-136 · View premium feature · `viewPremiumFeature` · `Views/Premium/Popups/FeaturesPopup.xaml.cs:82`
- UG-137 · View video message advertisement · `viewVideoMessageAdvertisement` · `Controls/Gallery/GallerySponsoredContent.xaml.cs:170`

### Expression • ui/sticker_dialog.py and services/message_service.py

- UG-138 · Delete message reactions from sender · `deleteMessageReactionsFromSender` · `Controls/Messages/ReactionButton.cs:261`
- UG-139 · Get custom emoji reaction animations · `getCustomEmojiReactionAnimations` · `Controls/Cells/GroupCallMessageCell.xaml.cs:85`
- UG-140 · Get custom emoji stickers · `getCustomEmojiStickers` · `Controls/Chats/ChatAccountInfoHeader.xaml.cs:175`
- UG-141 · Get emoji categories · `getEmojiCategories` · `Controls/EmojiSearchBox.cs:221`
- UG-142 · Get emoji reaction · `getEmojiReaction` · `Controls/Cells/GroupCallMessageCell.xaml.cs:70`
- UG-143 · Get message added reactions · `getMessageAddedReactions` · `Controls/Views/InteractionsView.xaml.cs:188`
- UG-144 · Get sticker outline svg path · `getStickerOutlineSvgPath` · `Controls/Cells/WalletCollectibleCell.xaml.cs:114`
- UG-145 · Get trending sticker sets · `getTrendingStickerSets` · `Controls/LandingTips.xaml.cs:432`
- UG-146 · Report message reactions · `reportMessageReactions` · `Controls/Messages/ReactionButton.cs:257`
- UG-147 · Search emojis · `searchEmojis` · `Controls/Chats/AutocompleteCollection.cs:174`
- UG-148 · Search sticker set · `searchStickerSet` · `Controls/ProfileHeader.xaml.cs:2323`
- UG-149 · Set chat emoji status · `setChatEmojiStatus` · `Views/Stars/Popups/ReceivedGiftPopup.xaml.cs:2834`
- UG-150 · Set default reaction type · `setDefaultReactionType` · `Controls/Messages/EmojiMenuFlyout.xaml.cs:603`
- UG-151 · Set emoji status · `setEmojiStatus` · `Controls/Messages/EmojiMenuFlyout.xaml.cs:599`

### Personalization • ui/settings_dialog.py and ui/profile_dialog.py

- UG-152 · Add profile audio · `addProfileAudio` · `Views/Popups/PlaybackPopup.xaml.cs:799`
- UG-153 · Delete chat background · `deleteChatBackground` · `Controls/Chats/ChatThemeDrawer.xaml.cs:244`
- UG-154 · Get new chat privacy settings · `getNewChatPrivacySettings` · `Views/Popups/QrCodePopup.xaml.cs:792`
- UG-155 · Get profile share theme backdrops · `getProfileShareThemeBackdrops` · `Views/Popups/QrCodePopup.xaml.cs:1146`
- UG-156 · Get suitable personal chats · `getSuitablePersonalChats` · `Views/Settings/Popups/SettingsPersonalChatPopup.xaml.cs:106`
- UG-157 · Get user profile audios · `getUserProfileAudios` · `Views/Popups/SendAudiosPopup.xaml.cs:72`
- UG-158 · Remove profile audio · `removeProfileAudio` · `Views/Popups/PlaybackPopup.xaml.cs:822`
- UG-159 · Search background · `searchBackground` · `Controls/Cells/ChatThemeCell.xaml.cs:103`
- UG-160 · Set profile audio position · `setProfileAudioPosition` · `Views/Popups/PlaybackPopup.xaml.cs:765`
- UG-161 · Set profile share theme · `setProfileShareTheme` · `Views/Popups/QrCodePopup.xaml.cs:1223`
- UG-162 · Set user note · `setUserNote` · `Controls/ProfileHeader.xaml.cs:1829`

### Stories • no dedicated module found • ui/main_frame.py

- UG-163 · Activate story stealth mode · `activateStoryStealthMode` · `Views/Stories/Popups/StealthPopup.xaml.cs:158`
- UG-164 · Close story · `closeStory` · `Controls/Stories/StoryContent.xaml.cs:358`
- UG-165 · Create story album · `createStoryAlbum` · `Views/Stories/Popups/PostStoryPopup.xaml.cs:509`
- UG-166 · Get chat active stories · `getChatActiveStories` · `Controls/ActiveStoriesSegments.cs:134`
- UG-167 · Get chat story albums · `getChatStoryAlbums` · `Views/Stories/Popups/PostStoryPopup.xaml.cs:372`
- UG-168 · Get chats to post stories · `getChatsToPostStories` · `Views/Stories/Popups/PostStoryPopup.xaml.cs:215`
- UG-169 · Get close friends · `getCloseFriends` · `Views/Stories/Popups/PostStoryPopup.xaml.cs:590`
- UG-170 · Get live story available message senders · `getLiveStoryAvailableMessageSenders` · `Controls/Stories/Popups/StoryReactPopup.xaml.cs:320`
- UG-171 · Get live story top donors · `getLiveStoryTopDonors` · `Controls/Stories/Popups/StoryReactPopup.xaml.cs:108`
- UG-172 · Get story · `getStory` · `Controls/Messages/Service/MessagePhotoContent.xaml.cs:133`
- UG-173 · Get story available reactions · `getStoryAvailableReactions` · `Controls/PaintEntityLayer.xaml.cs:1847`
- UG-174 · Open story · `openStory` · `Controls/Stories/StoryContent.xaml.cs:1630`
- UG-175 · Reorder story albums · `reorderStoryAlbums` · `Views/Profile/ProfileStoriesTabPage.xaml.cs:423`
- UG-176 · Report story · `reportStory` · `Views/Popups/ReportStoryPopup.xaml.cs:59`
- UG-177 · Set close friends · `setCloseFriends` · `Views/Stories/Popups/PostStoryPopup.xaml.cs:673`
- UG-178 · Set live story message sender · `setLiveStoryMessageSender` · `Controls/Stories/StoryLiveInteractionBar.xaml.cs:666`
- UG-179 · Set story reaction · `setStoryReaction` · `Controls/Messages/EmojiMenuFlyout.xaml.cs:639`
