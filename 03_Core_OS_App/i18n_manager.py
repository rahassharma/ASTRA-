#!/usr/bin/env python3
"""
===================================================================================
ASTRA Internationalization (i18n) Manager — 22 Scheduled Indian Languages
===================================================================================
Provides translation service for all UI strings across 22 scheduled Indian languages.
Supports: en, hi, pa, doi, bn, te, ta, mr, gu, kn, ml, or, ur, as, mai, ks, ne, sa, sat, brx, mni, gom, sd

Author: ASTRA v2.0 | NCSC 2026-27
===================================================================================
"""

import json
import os
from typing import Dict, Optional, Any


class I18nManager:
    """
    Multi-language translation manager.
    Loads translations from JSON files and provides lookup service.
    """

    # All 22 scheduled Indian languages
    SUPPORTED_LANGUAGES = {
        'en': 'English',
        'hi': 'हिंदी (Hindi)',
        'pa': 'ਪੰਜਾਬੀ (Punjabi)',
        'doi': 'डोगरी (Dogri)',
        'bn': 'বাংলা (Bengali)',
        'te': 'తెలుగు (Telugu)',
        'ta': 'தமிழ் (Tamil)',
        'mr': 'मराठी (Marathi)',
        'gu': 'ગુજરાતી (Gujarati)',
        'kn': 'ಕನ್ನಡ (Kannada)',
        'ml': 'മലയാളം (Malayalam)',
        'or': 'ଓଡ଼ିଆ (Odia)',
        'ur': 'اردو (Urdu)',
        'as': 'অসমীয়া (Assamese)',
        'mai': 'मैथिली (Maithili)',
        'ks': 'کٲشُر (Kashmiri)',
        'ne': 'नेपाली (Nepali)',
        'sa': 'संस्कृतम् (Sanskrit)',
        'sat': 'ᱥᱟᱱᱛᅡᱲᱤ (Santali)',
        'brx': 'बड़ो (Bodo)',
        'mni': 'মৈতৈলোন্ (Manipuri)',
        'gom': 'कोंकणी (Konkani)',
        'sd': 'سنڌي (Sindhi)',
    }

    # RTL languages
    RTL_LANGUAGES = {'ur', 'ar', 'he', 'sd'}  # Urdu, Arabic, Hebrew, Sindhi

    def __init__(self, translations_dir: str = "lang"):
        self.translations_dir = translations_dir
        self.translations: Dict[str, Dict[str, str]] = {}
        self.default_lang = 'en'

        # Load all available translations
        self._load_translations()

    def _load_translations(self):
        """Load translation JSON files for all languages."""
        if not os.path.exists(self.translations_dir):
            os.makedirs(self.translations_dir, exist_ok=True)
            print(f"[i18n] Created {self.translations_dir} directory. Please add translation files.")
            return

        for lang_code in self.SUPPORTED_LANGUAGES.keys():
            file_path = os.path.join(self.translations_dir, f"{lang_code}.json")
            if os.path.exists(file_path):
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        self.translations[lang_code] = json.load(f)
                except Exception as e:
                    print(f"[i18n] Error loading {lang_code}.json: {e}")
                    self.translations[lang_code] = {}
            else:
                self.translations[lang_code] = {}

    def get(self, key: str, lang: Optional[str] = None, default: Optional[str] = None) -> str:
        """
        Get translated string for a key.

        Args:
            key: Translation key (e.g., 'setup.welcome_title')
            lang: Language code (defaults to self.default_lang)
            default: Default string if translation not found

        Returns: Translated string or default or key itself
        """
        if lang is None:
            lang = self.default_lang

        # Ensure language is supported
        if lang not in self.SUPPORTED_LANGUAGES:
            lang = self.default_lang

        # Try to find translation
        if lang in self.translations and key in self.translations[lang]:
            return self.translations[lang][key]

        # Fallback to English
        if lang != 'en' and 'en' in self.translations and key in self.translations['en']:
            return self.translations['en'][key]

        # Return default or key itself
        return default if default is not None else key

    def get_all_for_lang(self, lang: str) -> Dict[str, str]:
        """Get all translations for a language."""
        if lang not in self.translations:
            return self.translations.get('en', {})
        return self.translations[lang]

    def is_rtl(self, lang: str) -> bool:
        """Check if language uses right-to-left script."""
        return lang in self.RTL_LANGUAGES

    def get_language_name(self, lang_code: str, in_language: Optional[str] = None) -> str:
        """
        Get display name for a language.

        Args:
            lang_code: Language code
            in_language: Language to display the name in (default: English)

        Returns: Display name
        """
        if lang_code not in self.SUPPORTED_LANGUAGES:
            return lang_code

        display_name = self.SUPPORTED_LANGUAGES[lang_code]

        # Optionally translate the language name itself
        if in_language:
            name_key = f"language.{lang_code}"
            translated = self.get(name_key, in_language, None)
            if translated and translated != name_key:
                return translated

        return display_name

    def get_all_languages(self, in_language: Optional[str] = None) -> Dict[str, str]:
        """
        Get all supported languages with their names.

        Args:
            in_language: Display names in this language (default: English)

        Returns: Dict {code: name}
        """
        return {code: self.get_language_name(code, in_language) for code in self.SUPPORTED_LANGUAGES.keys()}


# Global i18n instance
_i18n_instance: Optional[I18nManager] = None


def get_i18n() -> I18nManager:
    """Get or create global i18n instance."""
    global _i18n_instance
    if _i18n_instance is None:
        _i18n_instance = I18nManager()
    return _i18n_instance


def t(key: str, lang: Optional[str] = None, default: Optional[str] = None) -> str:
    """Shorthand for translation lookup."""
    return get_i18n().get(key, lang, default)


if __name__ == "__main__":
    i18n = get_i18n()
    print("Supported languages:")
    for code, name in i18n.get_all_languages().items():
        rtl_marker = " (RTL)" if i18n.is_rtl(code) else ""
        print(f"  {code}: {name}{rtl_marker}")
