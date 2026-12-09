// AI Novel Translator - Fast UTF-8 / CJK / Fuzzy Glossary Filter Engine (v2.0)
// Features:
//  - True UTF-8 -> UTF-32 codepoint decoding (no broken multi-byte CJK matching)
//  - Unicode-aware case folding (ASCII, Fullwidth ASCII, Latin-1, Cyrillic)
//  - Proper Unicode / CJK punctuation & whitespace normalization
//  - Pre-built text index (word hash set + unigram/bigram position maps)
//  - Exact match with full multi-occurrence word-boundary verification
//  - Condensed (space/punctuation-free) CJK & multi-word match
//  - True Damerau-Levenshtein fuzzy search on codepoints using Pigeonhole Principle + local DP
//  - Smart partial-word matching with common-word filtering & word-boundary check
//  - Chunked multithreading (zero false sharing, zero overhead on small glossaries)

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstring>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#if defined(_WIN32)
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

namespace {

// Match result codes (0 = no match, non-zero = match type)
constexpr uint8_t MATCH_NONE      = 0;
constexpr uint8_t MATCH_EXACT     = 1;
constexpr uint8_t MATCH_CONDENSED = 2;
constexpr uint8_t MATCH_FUZZY     = 3;
constexpr uint8_t MATCH_PARTIAL   = 4;

// Feature flags for filter_glossary_ex
constexpr uint32_t FLAG_CONDENSED = 1u << 0;
constexpr uint32_t FLAG_FUZZY     = 1u << 1;
constexpr uint32_t FLAG_PARTIAL   = 1u << 2;
constexpr uint32_t FLAG_ALL       = FLAG_CONDENSED | FLAG_FUZZY | FLAG_PARTIAL;

// --- UTF-8 DECODING ---

std::vector<uint32_t> decode_utf8(const char* data, size_t len) {
    std::vector<uint32_t> out;
    out.reserve(len);
    size_t i = 0;
    while (i < len) {
        unsigned char c = static_cast<unsigned char>(data[i]);
        if (c < 0x80) {
            out.push_back(c);
            ++i;
        } else if ((c & 0xE0) == 0xC0 && i + 1 < len) {
            unsigned char c1 = static_cast<unsigned char>(data[i + 1]);
            if ((c1 & 0xC0) == 0x80) {
                uint32_t cp = ((c & 0x1Fu) << 6) | (c1 & 0x3Fu);
                out.push_back(cp);
                i += 2;
            } else {
                out.push_back(0xFFFD);
                ++i;
            }
        } else if ((c & 0xF0) == 0xE0 && i + 2 < len) {
            unsigned char c1 = static_cast<unsigned char>(data[i + 1]);
            unsigned char c2 = static_cast<unsigned char>(data[i + 2]);
            if ((c1 & 0xC0) == 0x80 && (c2 & 0xC0) == 0x80) {
                uint32_t cp = ((c & 0x0Fu) << 12) | ((c1 & 0x3Fu) << 6) | (c2 & 0x3Fu);
                out.push_back(cp);
                i += 3;
            } else {
                out.push_back(0xFFFD);
                ++i;
            }
        } else if ((c & 0xF8) == 0xF0 && i + 3 < len) {
            unsigned char c1 = static_cast<unsigned char>(data[i + 1]);
            unsigned char c2 = static_cast<unsigned char>(data[i + 2]);
            unsigned char c3 = static_cast<unsigned char>(data[i + 3]);
            if ((c1 & 0xC0) == 0x80 && (c2 & 0xC0) == 0x80 && (c3 & 0xC0) == 0x80) {
                uint32_t cp = ((c & 0x07u) << 18) | ((c1 & 0x3Fu) << 12) |
                              ((c2 & 0x3Fu) << 6) | (c3 & 0x3Fu);
                out.push_back(cp);
                i += 4;
            } else {
                out.push_back(0xFFFD);
                ++i;
            }
        } else {
            out.push_back(0xFFFD);
            ++i;
        }
    }
    return out;
}

// --- UNICODE CLASSIFICATION & NORMALIZATION ---

inline uint32_t normalize_cp(uint32_t cp) {
    // ASCII A-Z -> a-z
    if (cp >= 'A' && cp <= 'Z') return cp + 32;
    // Fullwidth ASCII letters & digits -> normal ASCII
    if (cp >= 0xFF21 && cp <= 0xFF3A) return (cp - 0xFF21) + 'a';
    if (cp >= 0xFF41 && cp <= 0xFF5A) return (cp - 0xFF41) + 'a';
    if (cp >= 0xFF10 && cp <= 0xFF19) return (cp - 0xFF10) + '0';
    // Cyrillic А-Я -> а-я, Ё -> ё
    if (cp >= 0x0410 && cp <= 0x042F) return cp + 0x20;
    if (cp == 0x0401) return 0x0451;
    // Latin-1 uppercase -> lowercase
    if (cp >= 0x00C0 && cp <= 0x00DE && cp != 0x00D7) return cp + 0x20;
    return cp;
}

inline bool is_latin_or_cyrillic_word_cp(uint32_t cp) {
    if ((cp >= 'a' && cp <= 'z') || (cp >= '0' && cp <= '9') || cp == '_') return true;
    if (cp >= 0x00C0 && cp <= 0x024F && cp != 0x00D7 && cp != 0x00F7) return true; // Latin Extended
    if ((cp >= 0x0400 && cp <= 0x04FF)) return true; // Cyrillic
    return false;
}

inline bool is_cjk_cp(uint32_t cp) {
    if (cp >= 0x4E00 && cp <= 0x9FFF) return true;   // CJK Unified Ideographs
    if (cp >= 0x3400 && cp <= 0x4DBF) return true;   // CJK Extension A
    if (cp >= 0xAC00 && cp <= 0xD7AF) return true;   // Hangul Syllables
    if (cp >= 0x1100 && cp <= 0x11FF) return true;   // Hangul Jamo
    if (cp >= 0x3130 && cp <= 0x318F) return true;   // Hangul Compatibility Jamo
    if (cp >= 0x3040 && cp <= 0x309F) return true;   // Hiragana
    if (cp >= 0x30A0 && cp <= 0x30FF) return true;   // Katakana
    if (cp >= 0x20000 && cp <= 0x2A6DF) return true; // CJK Extension B
    return false;
}

inline bool is_ignorable_for_condensed(uint32_t cp) {
    if (cp < 128) {
        return !((cp >= 'a' && cp <= 'z') || (cp >= '0' && cp <= '9'));
    }
    // Unicode whitespace / zero-width / BOM
    if (cp == 0x00A0 || cp == 0x3000 || cp == 0xFEFF) return true;
    if (cp >= 0x2000 && cp <= 0x206F) return true; // Spaces & General Punctuation (—, “, ”, …, etc.)
    if (cp >= 0x3001 && cp <= 0x303F) return true; // CJK Symbols and Punctuation (「」, 、, 。, etc.)
    if (cp == 0x00B7 || cp == 0x30FB || cp == 0xFF65) return true; // Middle dots (Katakana/Korean names)
    // Fullwidth punctuation (NOT letters/digits which are already folded to ASCII)
    if ((cp >= 0xFF01 && cp <= 0xFF0F) ||
        (cp >= 0xFF1A && cp <= 0xFF20) ||
        (cp >= 0xFF3B && cp <= 0xFF40) ||
        (cp >= 0xFF5B && cp <= 0xFF64)) {
        return true;
    }
    return false;
}

inline bool is_space_like(uint32_t cp) {
    return cp == ' ' || cp == '\t' || cp == '\n' || cp == '\r' ||
           cp == 0x00A0 || cp == 0x3000 || cp == '-' || cp == '_' ||
           cp == 0x00B7 || cp == 0x30FB;
}

inline uint64_t make_bigram(uint32_t a, uint32_t b) {
    return (static_cast<uint64_t>(a) << 32) | static_cast<uint64_t>(b);
}

inline uint64_t cp_bit(uint32_t cp) {
    // Spread both ASCII and CJK codepoints uniformly across 64 bits
    return 1ULL << ((cp * 2654435761u) >> 26);
}

inline int popcount64(uint64_t x) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_popcountll(x);
#else
    int cnt = 0;
    while (x) {
        x &= (x - 1);
        ++cnt;
    }
    return cnt;
#endif
}

// Common words that should NOT trigger partial multi-word matches on their own
const std::unordered_set<std::u32string>& get_stop_words() {
    static const std::unordered_set<std::u32string> stop = {
        // English function & very generic novel words
        U"the", U"and", U"for", U"with", U"from", U"that", U"this", U"into",
        U"over", U"under", U"upon", U"about", U"after", U"before", U"between",
        U"through", U"without", U"within", U"their", U"there", U"where", U"which",
        U"lord", U"lady", U"king", U"queen", U"prince", U"princess", U"emperor",
        U"empress", U"master", U"grand", U"great", U"high", U"elder", U"chief",
        U"saint", U"knight", U"duke", U"count", U"baron", U"captain", U"leader",
        U"dark", U"light", U"black", U"white", U"gold", U"golden", U"silver",
        U"blue", U"crimson", U"blood", U"shadow", U"flame", U"fire", U"frost",
        U"storm", U"wind", U"earth", U"iron", U"steel", U"stone", U"star",
        U"sword", U"blade", U"spear", U"staff", U"shield", U"armor", U"crown",
        U"ring", U"crystal", U"potion", U"scroll", U"book", U"soul", U"spirit",
        U"magic", U"mana", U"aura", U"power", U"force", U"skill", U"level",
        U"rank", U"class", U"grade", U"stage", U"realm", U"world", U"system",
        U"guild", U"tower", U"dungeon", U"gate", U"kingdom", U"empire", U"city",
        U"town", U"village", U"forest", U"mountain", U"island", U"valley",
        U"academy", U"school", U"temple", U"church", U"palace", U"castle",
        U"house", U"family", U"clan", U"sect", U"order", U"group", U"team",
        U"dragon", U"demon", U"angel", U"beast", U"monster", U"hunter", U"player",
        U"first", U"second", U"third", U"ancient", U"divine", U"holy", U"evil",
        U"heaven", U"heavenly", U"immortal", U"eternal", U"supreme", U"royal",
        // Russian generic words
        U"король", U"принц", U"мастер", U"лорд", U"тёмный", U"темный",
        U"светлый", U"великий", U"древний", U"меч", U"магия", U"гильдия",
        U"башня", U"город", U"клан", U"секта", U"орден", U"империя", U"дракон"
    };
    return stop;
}

// --- PRE-BUILT TEXT INDEX ---

struct TextIndex {
    std::vector<uint32_t> raw_lower;
    std::vector<uint32_t> raw_condensed;
    // Map each position in raw_condensed back to its index in raw_lower
    std::vector<uint32_t> condensed_to_raw;

    // Fast lookup tables
    std::unordered_set<std::u32string> word_set;
    std::unordered_map<uint32_t, std::vector<uint32_t>> raw_unigrams;
    std::unordered_map<uint64_t, std::vector<uint32_t>> raw_bigrams;
    std::unordered_map<uint32_t, std::vector<uint32_t>> cond_unigrams;
    std::unordered_map<uint64_t, std::vector<uint32_t>> cond_bigrams;

    void build(const char* raw_ptr) {
        size_t byte_len = std::strlen(raw_ptr);
        auto decoded = decode_utf8(raw_ptr, byte_len);

        raw_lower.resize(decoded.size());
        raw_condensed.reserve(decoded.size());
        condensed_to_raw.reserve(decoded.size());

        std::u32string cur_word;
        cur_word.reserve(32);

        for (size_t i = 0; i < decoded.size(); ++i) {
            uint32_t cp = normalize_cp(decoded[i]);
            raw_lower[i] = cp;

            // Collect whole words for O(1) word-boundary lookup
            if (is_latin_or_cyrillic_word_cp(cp)) {
                cur_word.push_back(cp);
            } else if (!cur_word.empty()) {
                word_set.insert(cur_word);
                cur_word.clear();
            }

            if (!is_ignorable_for_condensed(cp)) {
                raw_condensed.push_back(cp);
                condensed_to_raw.push_back(static_cast<uint32_t>(i));
            }
        }
        if (!cur_word.empty()) {
            word_set.insert(cur_word);
        }

        // Build position maps on raw_lower
        raw_unigrams.reserve(256);
        raw_bigrams.reserve(raw_lower.size() / 2 + 16);
        for (uint32_t i = 0; i < raw_lower.size(); ++i) {
            raw_unigrams[raw_lower[i]].push_back(i);
            if (i + 1 < raw_lower.size()) {
                raw_bigrams[make_bigram(raw_lower[i], raw_lower[i + 1])].push_back(i);
            }
        }

        // Build position maps on raw_condensed
        cond_unigrams.reserve(256);
        cond_bigrams.reserve(raw_condensed.size() / 2 + 16);
        for (uint32_t i = 0; i < raw_condensed.size(); ++i) {
            cond_unigrams[raw_condensed[i]].push_back(i);
            if (i + 1 < raw_condensed.size()) {
                cond_bigrams[make_bigram(raw_condensed[i], raw_condensed[i + 1])].push_back(i);
            }
        }
    }

    // Check if pattern occurs in target vector using pre-built position maps.
    // If require_boundaries is true, verifies word boundaries on BOTH ends across ALL occurrences.
    bool contains_exact(const std::vector<uint32_t>& pat, bool require_boundaries) const {
        if (pat.empty() || pat.size() > raw_lower.size()) return false;

        // Fast path: single-word whole-word lookup
        if (require_boundaries) {
            bool all_word_chars = true;
            for (uint32_t cp : pat) {
                if (!is_latin_or_cyrillic_word_cp(cp)) {
                    all_word_chars = false;
                    break;
                }
            }
            if (all_word_chars) {
                std::u32string w(pat.begin(), pat.end());
                return word_set.find(w) != word_set.end();
            }
        }

        const std::vector<uint32_t>* candidates = nullptr;
        if (pat.size() >= 2) {
            auto it = raw_bigrams.find(make_bigram(pat[0], pat[1]));
            if (it == raw_bigrams.end()) return false;
            candidates = &it->second;
        } else {
            auto it = raw_unigrams.find(pat[0]);
            if (it == raw_unigrams.end()) return false;
            candidates = &it->second;
        }

        const size_t m = pat.size();
        const size_t n = raw_lower.size();
        for (uint32_t pos : *candidates) {
            if (pos + m > n) continue;
            bool match = true;
            for (size_t j = (m >= 2 ? 2 : 1); j < m; ++j) {
                if (raw_lower[pos + j] != pat[j]) {
                    match = false;
                    break;
                }
            }
            if (!match) continue;

            if (require_boundaries) {
                if (pos > 0 && is_latin_or_cyrillic_word_cp(raw_lower[pos - 1])) continue;
                if (pos + m < n && is_latin_or_cyrillic_word_cp(raw_lower[pos + m])) continue;
            }
            return true;
        }
        return false;
    }

    // Search pattern in raw_condensed; optionally require left boundary in raw_lower
    bool contains_condensed(const std::vector<uint32_t>& pat, bool require_left_boundary) const {
        if (pat.empty() || pat.size() > raw_condensed.size()) return false;

        const std::vector<uint32_t>* candidates = nullptr;
        if (pat.size() >= 2) {
            auto it = cond_bigrams.find(make_bigram(pat[0], pat[1]));
            if (it == cond_bigrams.end()) return false;
            candidates = &it->second;
        } else {
            auto it = cond_unigrams.find(pat[0]);
            if (it == cond_unigrams.end()) return false;
            candidates = &it->second;
        }

        const size_t m = pat.size();
        const size_t n = raw_condensed.size();
        for (uint32_t pos : *candidates) {
            if (pos + m > n) continue;
            bool match = true;
            for (size_t j = (m >= 2 ? 2 : 1); j < m; ++j) {
                if (raw_condensed[pos + j] != pat[j]) {
                    match = false;
                    break;
                }
            }
            if (!match) continue;

            if (require_left_boundary) {
                uint32_t raw_pos = condensed_to_raw[pos];
                if (raw_pos > 0 && is_latin_or_cyrillic_word_cp(raw_lower[raw_pos - 1])) {
                    continue;
                }
            }
            return true;
        }
        return false;
    }
};

// Semi-global Damerau-Levenshtein (optimal string alignment) distance:
// Checks if `pat` (length m) matches ANY substring of `text[win_start .. win_end)` with <= max_k edits
// (substitutions, insertions, deletions, adjacent transpositions).
bool semi_global_damerau_levenshtein(
    const std::vector<uint32_t>& text,
    size_t win_start,
    size_t win_end,
    const std::vector<uint32_t>& pat,
    int max_k,
    bool require_left_boundary,
    const TextIndex& idx
) {
    const size_t m = pat.size();
    const size_t wlen = win_end - win_start;
    if (m == 0 || wlen == 0) return false;

    const size_t stride = wlen + 1;
    const size_t total_cells = (m + 1) * stride;

    // Zero heap allocations for normal-sized keys (up to ~60 chars)
    constexpr size_t STACK_LIMIT = 4096;
    int stack_dp[STACK_LIMIT];
    uint32_t stack_st[STACK_LIMIT];
    std::vector<int> heap_dp;
    std::vector<uint32_t> heap_st;

    int* dp = stack_dp;
    uint32_t* start_col = stack_st;
    if (total_cells > STACK_LIMIT) {
        heap_dp.assign(total_cells, max_k + 1);
        heap_st.assign(total_cells, 0);
        dp = heap_dp.data();
        start_col = heap_st.data();
    }

    // Row 0: pattern can start anywhere in window with cost 0
    for (size_t j = 0; j <= wlen; ++j) {
        dp[j] = 0;
        start_col[j] = static_cast<uint32_t>(j);
    }
    // Col 0: deleting i chars of pattern
    for (size_t i = 1; i <= m; ++i) {
        dp[i * stride] = static_cast<int>(i);
        start_col[i * stride] = 0;
    }

    for (size_t i = 1; i <= m; ++i) {
        int row_min = max_k + 1;
        const uint32_t pc = pat[i - 1];
        for (size_t j = 1; j <= wlen; ++j) {
            const uint32_t tc = text[win_start + j - 1];
            const int cost = (pc == tc) ? 0 : 1;

            // Substitution / match
            int best = dp[(i - 1) * stride + (j - 1)] + cost;
            uint32_t best_start = start_col[(i - 1) * stride + (j - 1)];

            // Deletion from pattern
            int del_cost = dp[(i - 1) * stride + j] + 1;
            if (del_cost < best) {
                best = del_cost;
                best_start = start_col[(i - 1) * stride + j];
            }

            // Insertion into pattern (extra char in text)
            int ins_cost = dp[i * stride + (j - 1)] + 1;
            if (ins_cost < best) {
                best = ins_cost;
                best_start = start_col[i * stride + (j - 1)];
            }

            // Adjacent transposition (e.g., "Doloers" vs "Dolores")
            if (i >= 2 && j >= 2 &&
                pc == text[win_start + j - 2] &&
                pat[i - 2] == tc) {
                int trans_cost = dp[(i - 2) * stride + (j - 2)] + 1;
                if (trans_cost < best) {
                    best = trans_cost;
                    best_start = start_col[(i - 2) * stride + (j - 2)];
                }
            }

            dp[i * stride + j] = best;
            start_col[i * stride + j] = best_start;
            if (best < row_min) row_min = best;
        }
        // Early exit if entire row exceeds max_k
        if (row_min > max_k) return false;
    }

    // Check final row
    const size_t last_row = m * stride;
    for (size_t j = 1; j <= wlen; ++j) {
        if (dp[last_row + j] <= max_k) {
            if (!require_left_boundary) return true;
            // Verify match starts on a word boundary in raw_lower
            size_t match_cond_start = win_start + start_col[last_row + j];
            if (match_cond_start < idx.condensed_to_raw.size()) {
                uint32_t raw_pos = idx.condensed_to_raw[match_cond_start];
                if (raw_pos == 0 || !is_latin_or_cyrillic_word_cp(idx.raw_lower[raw_pos - 1])) {
                    return true;
                }
            }
        }
    }
    return false;
}

// Pigeonhole-indexed fuzzy search on raw_condensed:
// Splits pattern into (k + 1) disjoint pieces; any match with <= k edits MUST contain
// at least one piece verbatim (for substitutions/insertions/deletions; for a single
// transposition across a boundary with k=1, we also verify with standard k+1 pieces
// or allow adjacent check; note that splitting into k+1 pieces guarantees exact match
// for standard Levenshtein, and for k>=1 transpositions rarely split all boundaries).
bool fuzzy_search_indexed(
    const TextIndex& idx,
    const std::vector<uint32_t>& pat,
    int max_k,
    bool require_left_boundary
) {
    const size_t m = pat.size();
    const size_t n = idx.raw_condensed.size();
    if (m == 0 || n == 0 || max_k <= 0) return false;

    const int num_pieces = max_k + 1;
    // Precompute 64-bit character signature of pattern for O(1) lower-bound pruning
    uint64_t pat_mask = 0;
    for (uint32_t cp : pat) pat_mask |= cp_bit(cp);

    // Track checked window starts to avoid redundant DP runs
    std::vector<uint32_t> checked_starts;
    checked_starts.reserve(16);

    for (int p = 0; p < num_pieces; ++p) {
        const size_t p_start = (m * static_cast<size_t>(p)) / static_cast<size_t>(num_pieces);
        const size_t p_end   = (m * static_cast<size_t>(p + 1)) / static_cast<size_t>(num_pieces);
        const size_t p_len   = p_end - p_start;
        if (p_len == 0) continue;

        const std::vector<uint32_t>* candidates = nullptr;
        if (p_len >= 2) {
            auto it = idx.cond_bigrams.find(make_bigram(pat[p_start], pat[p_start + 1]));
            if (it == idx.cond_bigrams.end()) continue;
            candidates = &it->second;
        } else {
            auto it = idx.cond_unigrams.find(pat[p_start]);
            if (it == idx.cond_unigrams.end()) continue;
            candidates = &it->second;
        }

        for (uint32_t pos : *candidates) {
            if (pos + p_len > n) continue;

            // Verify rest of piece matches exactly
            bool piece_ok = true;
            for (size_t j = (p_len >= 2 ? 2 : 1); j < p_len; ++j) {
                if (idx.raw_condensed[pos + j] != pat[p_start + j]) {
                    piece_ok = false;
                    break;
                }
            }
            if (!piece_ok) continue;

            // Compute local verification window around estimated pattern start
            const size_t est_start = (pos >= p_start) ? (pos - p_start) : 0;
            const size_t win_start = (est_start >= static_cast<size_t>(max_k))
                                         ? (est_start - static_cast<size_t>(max_k))
                                         : 0;
            const size_t win_end = std::min(n, est_start + m + static_cast<size_t>(max_k) + 1);

            // Deduplicate identical windows
            bool seen = false;
            for (uint32_t prev_ws : checked_starts) {
                if (prev_ws == static_cast<uint32_t>(win_start)) {
                    seen = true;
                    break;
                }
            }
            if (seen) continue;
            if (checked_starts.size() < 64) {
                checked_starts.push_back(static_cast<uint32_t>(win_start));
            }

            // Mathematical lower-bound prune: if > max_k unique pattern chars are absent
            // from the window, Damerau-Levenshtein distance is strictly > max_k.
            uint64_t win_mask = 0;
            for (size_t wi = win_start; wi < win_end; ++wi) {
                win_mask |= cp_bit(idx.raw_condensed[wi]);
            }
            if (popcount64(pat_mask & ~win_mask) > max_k) {
                continue;
            }

            if (semi_global_damerau_levenshtein(
                    idx.raw_condensed, win_start, win_end, pat, max_k, require_left_boundary, idx)) {
                return true;
            }
        }
    }
    return false;
}

uint8_t match_single_key(const TextIndex& idx, const char* key_ptr, uint32_t flags) {
    if (!key_ptr || key_ptr[0] == '\0') return MATCH_NONE;

    const size_t byte_len = std::strlen(key_ptr);
    auto key_decoded = decode_utf8(key_ptr, byte_len);
    if (key_decoded.empty()) return MATCH_NONE;

    std::vector<uint32_t> key_lower;
    std::vector<uint32_t> key_condensed;
    key_lower.reserve(key_decoded.size());
    key_condensed.reserve(key_decoded.size());

    bool has_cjk = false;
    bool is_pure_latin_or_cyrillic = true;
    bool has_space_sep = false;

    for (uint32_t raw_cp : key_decoded) {
        uint32_t cp = normalize_cp(raw_cp);
        key_lower.push_back(cp);
        if (is_cjk_cp(cp)) has_cjk = true;
        if (is_space_like(cp)) has_space_sep = true;
        if (!is_latin_or_cyrillic_word_cp(cp) && !is_ignorable_for_condensed(cp)) {
            is_pure_latin_or_cyrillic = false;
        }
        if (!is_ignorable_for_condensed(cp)) {
            key_condensed.push_back(cp);
        }
    }

    const size_t u_len = key_lower.size();
    const size_t c_len = key_condensed.size();
    if (c_len == 0) return MATCH_NONE;

    // --- 1. EXACT SEARCH ---
    // For short non-CJK words (len < 4), strictly require word boundaries across ALL occurrences.
    bool need_word_bounds = (!has_cjk && is_pure_latin_or_cyrillic && u_len < 4);
    if (idx.contains_exact(key_lower, need_word_bounds)) {
        return MATCH_EXACT;
    }

    // --- 2. CONDENSED SEARCH (punctuation & whitespace ignored) ---
    if ((flags & FLAG_CONDENSED) != 0) {
        bool allow_condensed = has_cjk ? (c_len >= 2) : (c_len >= 4);
        if (allow_condensed) {
            // For shorter non-CJK words (<= 5 chars), require left word boundary to avoid matching inside unrelated words
            bool req_left = (!has_cjk && c_len <= 5);
            if (idx.contains_condensed(key_condensed, req_left)) {
                return MATCH_CONDENSED;
            }
        }
    }

    // --- 3. FUZZY SEARCH (Unicode codepoint Damerau-Levenshtein) ---
    if ((flags & FLAG_FUZZY) != 0) {
        int allowed_errors = 0;
        if (has_cjk) {
            if (c_len >= 3 && c_len <= 5) allowed_errors = 1;
            else if (c_len >= 6) allowed_errors = 2;
        } else {
            // Skip fuzzy for <= 3 letter Latin/Cyrillic words (way too noisy: "Kim" -> "him", "dim", "kid")
            if (c_len >= 4 && c_len <= 7) allowed_errors = 1;
            else if (c_len >= 8 && c_len <= 12) allowed_errors = 2;
            else if (c_len >= 13) allowed_errors = 3;
        }

        if (allowed_errors > 0) {
            // For Latin/Cyrillic fuzzy matches of <= 6 chars, require left word boundary
            bool req_left = (!has_cjk && c_len <= 6);
            if (fuzzy_search_indexed(idx, key_condensed, allowed_errors, req_left)) {
                return MATCH_FUZZY;
            }
        }
    }

    // --- 4. PARTIAL SEARCH (for multi-word keys like "Sung Jinwoo" or "Ким Докча") ---
    if ((flags & FLAG_PARTIAL) != 0 && has_space_sep) {
        const auto& stop_words = get_stop_words();
        size_t pos = 0;
        while (pos < key_lower.size()) {
            while (pos < key_lower.size() && is_space_like(key_lower[pos])) ++pos;
            size_t start = pos;
            while (pos < key_lower.size() && !is_space_like(key_lower[pos])) ++pos;
            if (pos <= start) continue;

            std::vector<uint32_t> token;
            token.reserve(pos - start);
            bool tok_cjk = false;
            bool tok_word = true;
            for (size_t i = start; i < pos; ++i) {
                uint32_t cp = key_lower[i];
                if (!is_ignorable_for_condensed(cp)) {
                    token.push_back(cp);
                    if (is_cjk_cp(cp)) tok_cjk = true;
                    if (!is_latin_or_cyrillic_word_cp(cp)) tok_word = false;
                }
            }
            if (token.empty()) continue;

            if (tok_cjk) {
                if (token.size() >= 2 && idx.contains_condensed(token, false)) {
                    return MATCH_PARTIAL;
                }
            } else if (tok_word && token.size() >= 4) {
                std::u32string w(token.begin(), token.end());
                if (stop_words.find(w) == stop_words.end()) {
                    // Whole-word O(1) lookup eliminates "king" matching "thinking"
                    if (idx.word_set.find(w) != idx.word_set.end()) {
                        return MATCH_PARTIAL;
                    }
                }
            }
        }
    }

    return MATCH_NONE;
}

} // namespace

extern "C" {

EXPORT int glossary_filter_version() {
    return 200; // v2.0
}

EXPORT void filter_glossary_ex(
    const char* raw_text_ptr,
    const char** keys_ptr,
    int keys_count,
    uint32_t flags,
    uint8_t* results
) {
    if (!raw_text_ptr || !keys_ptr || !results || keys_count <= 0) return;

    TextIndex idx;
    idx.build(raw_text_ptr);

    // Avoid thread-spawn overhead on small glossaries
    constexpr int PARALLEL_THRESHOLD = 256;
    if (keys_count < PARALLEL_THRESHOLD) {
        for (int i = 0; i < keys_count; ++i) {
            results[i] = match_single_key(idx, keys_ptr[i], flags);
        }
        return;
    }

    unsigned int hw = std::thread::hardware_concurrency();
    if (hw == 0) hw = 4;
    unsigned int num_threads = std::min(hw, static_cast<unsigned int>(keys_count / 128));
    if (num_threads < 2) {
        for (int i = 0; i < keys_count; ++i) {
            results[i] = match_single_key(idx, keys_ptr[i], flags);
        }
        return;
    }

    // Contiguous chunk partitioning eliminates false sharing on `results`
    std::vector<std::thread> threads;
    threads.reserve(num_threads);
    const int chunk = (keys_count + static_cast<int>(num_threads) - 1) / static_cast<int>(num_threads);

    for (unsigned int t = 0; t < num_threads; ++t) {
        const int begin = static_cast<int>(t) * chunk;
        const int end = std::min(keys_count, begin + chunk);
        if (begin >= end) break;

        threads.emplace_back([&, begin, end]() {
            for (int i = begin; i < end; ++i) {
                results[i] = match_single_key(idx, keys_ptr[i], flags);
            }
        });
    }

    for (auto& th : threads) {
        if (th.joinable()) th.join();
    }
}

// Backward-compatible entry point (same signature as v1, bool* == uint8_t*)
EXPORT void filter_glossary(
    const char* raw_text_ptr,
    const char** keys_ptr,
    int keys_count,
    uint8_t* results
) {
    filter_glossary_ex(raw_text_ptr, keys_ptr, keys_count, FLAG_ALL, results);
}

} // extern "C"
