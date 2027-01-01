# Interface translations

BlindPilot selects its interface language at startup from the system locale.
Set the environment variable `BLINDPILOT_LANGUAGE` to a language code to
override it. Use `it` for Italian, `pl` for Polish or `en` for English. An
unsupported language or an untranslated message falls back to English.

Use `tr("English message")` for text BlindPilot displays or speaks. For
interpolated messages, pass named fields to `tr` so translators can move them.
For example, `tr("Open {file}", file=path)` lets a translation place the file
name anywhere in the sentence. Keep the field names in every translation.
Use `menu_label` for menu labels with optional tab-separated shortcuts.
The ampersand in a menu label marks its access key. Check that menu access
keys stay unique on each menu and that the keyboard shortcuts still work.

Register each catalog in `localization.CATALOGS` at import time with a static
Python import in `localization.py` so it is included in frozen builds. Keep
command names, configuration values, and data from users or backends outside
the catalog. Translate display labels when creating the interface.
