import Foundation

/// A Dump ID is how people find each other, shown as `@sam_lee` (TASK-60).
///
/// The rules match the server: 3–20 characters; lowercase ASCII letters,
/// digits, `_` and `.`; starts with a letter. Input is trimmed, a leading `@`
/// is dropped, and it is lowercased, exactly as the server stores it.
enum DumpID {
    private static let allowed = Set("abcdefghijklmnopqrstuvwxyz0123456789_.".unicodeScalars)

    /// The form the server stores: trimmed, without `@`, lowercased.
    static func normalize(_ input: String) -> String {
        var value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        if value.hasPrefix("@") { value.removeFirst() }
        return value.lowercased()
    }

    /// Why a normalized Dump ID is not allowed, or `nil` when it is.
    static func problem(with id: String) -> String? {
        let scalars = Array(id.unicodeScalars)
        if scalars.count < 3 { return "Use at least 3 characters." }
        if scalars.count > 20 { return "Use at most 20 characters." }
        guard let first = scalars.first, ("a"..."z").contains(first) else {
            return "Start with a letter."
        }
        guard scalars.allSatisfy(allowed.contains) else {
            return "Use only letters, numbers, _ and ."
        }
        return nil
    }

    /// Whether a normalized Dump ID follows the rules.
    static func isValid(_ id: String) -> Bool { problem(with: id) == nil }

    /// The `dump://user/<id>` link that QR codes and the share sheet carry.
    static func link(for id: String) -> URL {
        var parts = URLComponents()
        parts.scheme = "dump"
        parts.host = "user"
        parts.path = "/" + id
        return parts.url!
    }

    /// The Dump ID in a `dump://user/<id>` link, or `nil` for any other URL.
    static func id(fromLink url: URL) -> String? {
        guard url.scheme?.lowercased() == "dump", url.host()?.lowercased() == "user" else {
            return nil
        }
        let parts = url.pathComponents.filter { $0 != "/" }
        guard parts.count == 1 else { return nil }
        let id = normalize(parts[0])
        return isValid(id) ? id : nil
    }

    /// The Dump ID in scanned QR text: a Dump link, or a plain `@id`.
    static func id(fromScannedText text: String) -> String? {
        if let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
           url.scheme != nil {
            return id(fromLink: url)
        }
        let id = normalize(text)
        return isValid(id) ? id : nil
    }
}
