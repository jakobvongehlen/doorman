# Changing Doorman's setup

You may adjust Doorman itself within limits:

```sh
doorman read doorman.plugins            # what's set up, its settings, what you may change (agent_settings)
doorman read doorman.plugin_types       # kinds of plugin, what each needs, which you may set up
doorman call doorman.configure plugin=mail set:='{"archive_months": 24}'
doorman call doorman.install type=caldav name=work_calendar settings:='{"url": "https://cloud.example.com/remote.php/dav/"}'
doorman call doorman.disable plugin=mail tool=send     # or read_only:=true, or the whole plugin
```

- `configure` changes only the settings a plugin lists under `agent_settings` (archive options,
  folders, which calendars, time zones). Server addresses, sender addresses, credentials and anything
  that affects approvals are the owner's; a refusal says which settings you may change. Which
  calendars, task lists and address books (`agent_narrow`) you may only narrow: keep fewer of the
  owner's choice, never add one back or clear it. Lists under `agent_add_only` (mail folders not to
  archive) you may only add to. `folders.drafts` means only that key of `folders`
  (`set:='{"folders": {"drafts": "Entwürfe"}}'`); the other keys, such as `sent`, stay the owner's.
- `install` sets up a plugin of a kind that's already installed. It starts **switched off**: the owner
  checks it, adds the password or sign-in, and switches it on. Tell them you did it and why.
- `disable` only switches things off. You can't switch anything on, set credentials, change the
  injection guard, trust lists or keys, or install plugin code.
- Every change is in the journal under your key, and the owner can revert it.
