package com.adamcasada.travel.core.pairing

import java.net.Inet4Address
import java.net.InetAddress
import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

/**
 * A device's pairing with the Travel server: where to send uploads and the upload token
 * (docs/companion-upload.md). [toString] never shows the token.
 */
class Pairing(val server: String, val token: String) {
    /** The first 8 characters, as the Upload devices page lists them (`upl_abcd`). */
    val tokenPrefix: String get() = token.take(8)

    /** `<server>/api/v1/`: every endpoint the app calls is under it. */
    val apiBase: String get() = "$server/api/v1/"

    val host: String get() = URI(server).host

    override fun equals(other: Any?): Boolean = other is Pairing && other.server == server && other.token == token

    override fun hashCode(): Int = 31 * server.hashCode() + token.hashCode()

    override fun toString(): String = "Pairing(server=$server, token=$tokenPrefix…)"
}

class PairLinkException(val reason: Reason) : Exception(reason.name) {
    enum class Reason {
        /** Not `com.adamcasada.travel:/pair?…` at all. */
        NOT_A_PAIR_LINK,

        /** `server` is missing or isn't a plain `https://host[:port][/path]` address. */
        BAD_SERVER,

        /** `server` is `http://`: refused in release builds, and to public hosts in any build. */
        CLEARTEXT,

        /** `token` is missing or isn't `upl_` plus 43 characters. */
        BAD_TOKEN,
    }
}

/**
 * Parses the pairing link the Upload devices page shows as a QR code and a link:
 * `com.adamcasada.travel:/pair?server=<server>&token=upl_…` (D-290).
 *
 * Only `https` servers, unless [allowLanCleartext] (debug builds, for the dev stack before go-live)
 * and the host is a private address or a LAN name. A server may have a path prefix; it may not
 * carry credentials, a query or a fragment.
 */
object PairLink {
    const val SCHEME = "com.adamcasada.travel"
    private val TOKEN = Regex("^upl_[A-Za-z0-9_-]{43}$")

    fun parse(text: String, allowLanCleartext: Boolean): Pairing {
        val uri = try {
            URI(text.trim())
        } catch (_: URISyntaxException) {
            throw PairLinkException(PairLinkException.Reason.NOT_A_PAIR_LINK)
        }
        // `com.adamcasada.travel:/pair?…` (what the server sends) or `…://pair?…` (hand-typed).
        val path = if (uri.rawAuthority != null) "/" + uri.rawAuthority + (uri.rawPath ?: "") else uri.rawPath
        if (!SCHEME.equals(uri.scheme, ignoreCase = true) || path?.trimEnd('/') != "/pair") {
            throw PairLinkException(PairLinkException.Reason.NOT_A_PAIR_LINK)
        }
        val params = query(uri.rawQuery)
        val server = normaliseServer(params["server"], allowLanCleartext)
        val token = params["token"]
        if (token == null || !TOKEN.matches(token)) throw PairLinkException(PairLinkException.Reason.BAD_TOKEN)
        return Pairing(server, token)
    }

    /** `https://host[:port][/prefix]` without a trailing slash, or [PairLinkException]. */
    fun normaliseServer(value: String?, allowLanCleartext: Boolean): String {
        if (value.isNullOrBlank()) throw PairLinkException(PairLinkException.Reason.BAD_SERVER)
        val uri = try {
            URI(value.trim())
        } catch (_: URISyntaxException) {
            throw PairLinkException(PairLinkException.Reason.BAD_SERVER)
        }
        val scheme = uri.scheme?.lowercase()
        val host = uri.host
        if (scheme !in setOf("https", "http") || host.isNullOrEmpty() || uri.rawUserInfo != null ||
            uri.rawQuery != null || uri.rawFragment != null
        ) {
            throw PairLinkException(PairLinkException.Reason.BAD_SERVER)
        }
        if (scheme == "http" && !(allowLanCleartext && isPrivateHost(host))) {
            throw PairLinkException(PairLinkException.Reason.CLEARTEXT)
        }
        val port = if (uri.port == -1) "" else ":${uri.port}"
        val path = (uri.rawPath ?: "").trimEnd('/')
        return "$scheme://${host.lowercase()}$port$path"
    }

    /**
     * A host plain HTTP may go to in a debug build: a private, loopback, link-local or
     * carrier-grade NAT (VPN) address, or a LAN name (no dot, `.lan`, `.local`, `.home.arpa`,
     * `.internal`). Literal addresses only: names are never resolved here.
     */
    fun isPrivateHost(host: String): Boolean {
        val h = host.lowercase().removePrefix("[").removeSuffix("]")
        if (IPV4.matches(h)) {
            val b = h.split('.').map { it.toInt() }
            if (b.any { it > 255 }) return false
            return b[0] == 10 || b[0] == 127 ||
                (b[0] == 172 && b[1] in 16..31) ||
                (b[0] == 192 && b[1] == 168) ||
                (b[0] == 169 && b[1] == 254) ||
                (b[0] == 100 && b[1] in 64..127)
        }
        if (h.contains(':')) {
            // An IPv6 literal: getByName parses it without a lookup.
            val addr = try {
                InetAddress.getByName(h)
            } catch (_: Exception) {
                return false
            }
            if (addr is Inet4Address) return false
            val first = addr.address[0].toInt() and 0xff
            return addr.isLoopbackAddress || addr.isLinkLocalAddress || (first and 0xfe) == 0xfc
        }
        if (!HOSTNAME.matches(h)) return false
        return !h.contains('.') || LAN_SUFFIXES.any { h.endsWith(it) }
    }

    private val IPV4 = Regex("^\\d{1,3}(\\.\\d{1,3}){3}$")
    private val HOSTNAME = Regex("^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
    private val LAN_SUFFIXES = listOf(".lan", ".local", ".home.arpa", ".internal")

    private fun query(raw: String?): Map<String, String> {
        if (raw.isNullOrEmpty()) return emptyMap()
        val out = LinkedHashMap<String, String>()
        for (part in raw.split('&')) {
            val eq = part.indexOf('=')
            if (eq <= 0) continue
            val key = decode(part.substring(0, eq))
            // The first value wins; a repeated key can't override what came first.
            out.putIfAbsent(key, decode(part.substring(eq + 1)))
        }
        return out
    }

    // Percent-decoding only: URLDecoder would also turn '+' into a space.
    private fun decode(s: String): String = URLDecoder.decode(s.replace("+", "%2B"), StandardCharsets.UTF_8)
}
