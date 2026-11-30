/*
 * Copyright © 2026 xfce4-terminal-remote-perf contributors
 *
 * This library is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Lesser General Public License as published
 * by the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public License
 * along with this library.  If not, see <https://www.gnu.org/licenses/>.
 */

/* GLib 2.56 (EL8) shims for what VTE 0.84 uses from GLib 2.58 .. 2.80.
 *
 * Every definition here is guarded by the GLib version (or by the symbol's absence), so with a
 * new enough GLib this header defines nothing and upstream's code is compiled unchanged. The
 * GUri subset uses VTE-private names behind macros, so a build made against GLib 2.56 never
 * defines g_uri_* symbols of its own that could shadow GLib's when run on a newer GLib.
 */

#pragma once

#include <string.h>

#include <glib.h>
#include <glib-object.h>

/* GLib 2.58 */
#if !GLIB_CHECK_VERSION(2, 58, 0)
#define g_assert_cmpfloat_with_epsilon(n1, n2, epsilon) \
        G_STMT_START { \
                double __n1 = (n1), __n2 = (n2), __epsilon = (epsilon); \
                if ((__n1 > __n2 ? __n1 - __n2 : __n2 - __n1) < __epsilon) ; else \
                        g_assertion_message_cmpnum(G_LOG_DOMAIN, __FILE__, __LINE__, G_STRFUNC, \
                                                   #n1 " == " #n2 " (+/- " #epsilon ")", \
                                                   __n1, "==", __n2, 'f'); \
        } G_STMT_END
#endif

/* GLib 2.70 */
#if !GLIB_CHECK_VERSION(2, 70, 0)
#define g_source_set_static_name(source, name) g_source_set_name((source), (name))
#endif

/* GLib 2.74 */
#ifndef G_NO_INLINE
#define G_NO_INLINE __attribute__((__noinline__))
#endif

/* GLib 2.80 moved G_DEFINE_TYPE's once-init onto these names; older GLib uses gsize with
 * g_once_init_enter/leave for the same thing. vtegtype.hh copies the newer macro body. */
#ifndef _g_type_once_init_enter
typedef gsize _g_type_once_init_type;
#define _g_type_once_init_enter(location) g_once_init_enter(location)
#define _g_type_once_init_leave(location, result) g_once_init_leave((location), (gsize)(result))
#endif

/* GLib 2.66: GUri. The subset VTE uses (termprop URIs, OSC 7's current directory): parse an
 * absolute RFC 3986 URI, its scheme (lower-cased, as GLib does), and the URI string back. */
#if !GLIB_CHECK_VERSION(2, 66, 0)

typedef struct _GUri GUri; /* GLib's own spelling; vte/vteterminal.h declares it too */

typedef enum {
        G_URI_FLAGS_NONE = 0,
        G_URI_FLAGS_ENCODED = 1 << 3,
} GUriFlags;

struct _GUri {
        gint ref_count;
        char* string;
        char* scheme;
};

/* What GLib's g_uri_parse() rejects, with either flag VTE passes (checked against GLib 2.90):
 * no valid scheme, a "%" not followed by two hex digits, a non-numeric port. Anything else,
 * including spaces, control characters and UTF-8, is accepted, as GLib accepts it. */
static inline char const*
vte_compat_uri_problem(char const* uri_string, char const** scheme_end) noexcept
{
        auto const* p = uri_string;
        if (g_ascii_isalpha(*p)) {
                do
                        p++;
                while (g_ascii_isalnum(*p) || *p == '+' || *p == '-' || *p == '.');
        }
        if (p == uri_string || *p != ':')
                return "URI is not absolute";
        *scheme_end = p;
        for (auto const* q = p; *q; q++) {
                if (*q == '%' && !(g_ascii_isxdigit(q[1]) && g_ascii_isxdigit(q[2])))
                        return "Invalid %-encoding in URI";
        }
        if (p[1] == '/' && p[2] == '/') {
                auto const* host = p + 3;
                auto const* end = host + strcspn(host, "/?#");
                for (auto const* at = host; at < end; at++) {
                        if (*at == '@')
                                host = at + 1;
                }
                auto const* colon = (char const*)nullptr;
                if (*host == '[') {
                        auto const* close = (char const*)memchr(host, ']', end - host);
                        colon = close && close + 1 < end && close[1] == ':' ? close + 1 : nullptr;
                } else {
                        colon = (char const*)memchr(host, ':', end - host);
                }
                for (auto const* q = colon ? colon + 1 : end; q < end; q++) {
                        if (!g_ascii_isdigit(*q))
                                return "Could not parse port in URI";
                }
        }
        return nullptr;
}

static inline GUri*
vte_compat_uri_parse(char const* uri_string,
                     GUriFlags flags,
                     GError** error) noexcept
{
        (void)flags; /* the string is kept as given either way */
        auto const* p = uri_string;
        if (auto const problem = uri_string ? vte_compat_uri_problem(uri_string, &p) : "URI is NULL") {
                g_set_error_literal(error, g_quark_from_static_string("vte-compat-uri-error-quark"), 0, problem);
                return nullptr;
        }
        auto uri = g_new0(GUri, 1);
        uri->ref_count = 1;
        uri->string = g_strdup(uri_string);
        uri->scheme = g_ascii_strdown(uri_string, p - uri_string);
        return uri;
}

static inline char const*
vte_compat_uri_get_scheme(GUri* uri) noexcept
{
        return uri->scheme;
}

static inline char*
vte_compat_uri_to_string(GUri* uri) noexcept
{
        return g_strdup(uri->string);
}

static inline GUri*
vte_compat_uri_ref(GUri* uri) noexcept
{
        g_atomic_int_inc(&uri->ref_count);
        return uri;
}

static inline void
vte_compat_uri_unref(GUri* uri) noexcept
{
        if (g_atomic_int_dec_and_test(&uri->ref_count)) {
                g_free(uri->string);
                g_free(uri->scheme);
                g_free(uri);
        }
}

/* Not named "GUri": on a newer GLib at run time that name belongs to GLib's own type. */
static inline GType
vte_compat_uri_get_type(void) noexcept
{
        static gsize type_id = 0;
        if (g_once_init_enter(&type_id)) {
                auto type = g_type_from_name("VteCompatUri");
                if (!type)
                        type = g_boxed_type_register_static("VteCompatUri",
                                                            (GBoxedCopyFunc)vte_compat_uri_ref,
                                                            (GBoxedFreeFunc)vte_compat_uri_unref);
                g_once_init_leave(&type_id, type);
        }
        return type_id;
}

#define g_uri_parse vte_compat_uri_parse
#define g_uri_get_scheme vte_compat_uri_get_scheme
#define g_uri_to_string vte_compat_uri_to_string
#define g_uri_ref vte_compat_uri_ref
#define g_uri_unref vte_compat_uri_unref
#define G_TYPE_URI (vte_compat_uri_get_type())

#endif /* GLib < 2.66 */
