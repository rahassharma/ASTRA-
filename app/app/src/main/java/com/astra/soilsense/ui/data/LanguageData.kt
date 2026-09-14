package com.astra.soilsense.ui.data

/** One selectable UI language, matching Core_UI.html's hardcoded `languages` array. */
data class LanguageOption(val code: String, val label: String, val dir: String)

/** Native port of Core_UI.html's `languages` JS array (see extracted.js). Kept as a local
 *  constant here for the same reason the web app keeps it hardcoded rather than fetched --
 *  it's a fixed list of the languages ASTRA's own copy has been localized into. */
val languages: List<LanguageOption> = listOf(
    LanguageOption("en", "English", "ltr"),
    LanguageOption("as", "অসমীয়া", "ltr"),
    LanguageOption("bn", "বাংলা", "ltr"),
    LanguageOption("brx", "बड़ो", "ltr"),
    LanguageOption("doi", "डोगरी", "ltr"),
    LanguageOption("gu", "ગુજરાતી", "ltr"),
    LanguageOption("hi", "हिन्दी", "ltr"),
    LanguageOption("kn", "ಕನ್ನಡ", "ltr"),
    LanguageOption("ks", "کٲشُر", "rtl"),
    LanguageOption("gom", "कोंकणी", "ltr"),
    LanguageOption("mai", "मैथिली", "ltr"),
    LanguageOption("ml", "മലയാളം", "ltr"),
    LanguageOption("mni", "ꯃꯤꯇꯩꯂꯣꯟ", "ltr"),
    LanguageOption("mr", "मराठी", "ltr"),
    LanguageOption("ne", "नेपाली", "ltr"),
    LanguageOption("or", "ଓଡ଼ିଆ", "ltr"),
    LanguageOption("pa", "ਪੰਜਾਬੀ", "ltr"),
    LanguageOption("sa", "संस्कृतम्", "ltr"),
    LanguageOption("sat", "ᱥᱟᱱᱛᱟᱲᱤ", "ltr"),
    LanguageOption("sd", "سنڌي", "rtl"),
    LanguageOption("ta", "தமிழ்", "ltr"),
    LanguageOption("te", "తెలుగు", "ltr"),
    LanguageOption("ur", "اردو", "rtl")
)
