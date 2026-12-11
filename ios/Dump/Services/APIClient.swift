import Foundation

/// Sends one HTTP request. A protocol so tests can answer without a network.
protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

/// The real network, through `URLSession`.
struct URLSessionTransport: HTTPTransport {
    var session: URLSession = .shared

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport("Not an HTTP response")
        }
        return (data, http)
    }
}

/// What went wrong with a call, by the server's status code.
enum APIError: Error, Equatable {
    /// 401: not signed in, or the token was refused.
    case unauthorized
    /// 403, with the server's reason (e.g. "Choose a Dump ID first").
    case forbidden(String)
    /// 404, with the server's reason.
    case notFound(String)
    /// 409, with the server's reason (e.g. "Dump ID is taken").
    case conflict(String)
    /// 400 or 422: the request was not acceptable.
    case invalid(String)
    /// 503: a service the server depends on (like Apple) is down.
    case unavailable
    /// Any other status.
    case server(Int)
    /// No answer: offline, timed out, or not HTTP.
    case transport(String)

    /// A sentence to show the person.
    var message: String {
        switch self {
        case .unauthorized: "Please sign in again."
        case let .forbidden(reason), let .notFound(reason), let .conflict(reason),
             let .invalid(reason):
            reason
        case .unavailable: "Sign-in is unavailable right now. Try again soon."
        case let .server(code): "Something went wrong (\(code)). Try again."
        case .transport: "Can't reach Dump. Check your connection."
        }
    }
}

/// JSON over HTTP to the Dump backend. Knows nothing about tokens it isn't given.
struct APIClient: Sendable {
    let baseURL: URL
    var transport: HTTPTransport = URLSessionTransport()

    /// Sends a request and decodes the JSON reply.
    func send<Reply: Decodable>(
        _ method: String,
        _ path: String,
        body: (any Encodable)? = nil,
        accessToken: String? = nil,
        as _: Reply.Type = Reply.self
    ) async throws -> Reply {
        let data = try await sendRaw(method, path, body: body, accessToken: accessToken)
        do {
            return try Self.decoder.decode(Reply.self, from: data)
        } catch {
            throw APIError.transport("Unexpected reply: \(error)")
        }
    }

    /// Sends a request whose reply has no body (204).
    func sendNoReply(
        _ method: String,
        _ path: String,
        body: (any Encodable)? = nil,
        accessToken: String? = nil
    ) async throws {
        _ = try await sendRaw(method, path, body: body, accessToken: accessToken)
    }

    private func sendRaw(
        _ method: String,
        _ path: String,
        body: (any Encodable)?,
        accessToken: String?
    ) async throws -> Data {
        var request = URLRequest(url: baseURL.appending(path: path))
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let accessToken {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            request.httpBody = try Self.encoder.encode(body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await transport.send(request)
        } catch let error as APIError {
            throw error
        } catch {
            throw APIError.transport(error.localizedDescription)
        }
        guard (200..<300).contains(response.statusCode) else {
            throw Self.error(status: response.statusCode, body: data)
        }
        return data
    }

    /// Maps a failed reply to an `APIError`, keeping the server's reason.
    static func error(status: Int, body: Data) -> APIError {
        let reason = detail(in: body)
        switch status {
        case 401: return .unauthorized
        case 403: return .forbidden(reason ?? "You can't do that.")
        case 404: return .notFound(reason ?? "Not found.")
        case 409: return .conflict(reason ?? "That changed. Try again.")
        case 400, 422: return .invalid(reason ?? "Please check what you entered.")
        case 503: return .unavailable
        default: return .server(status)
        }
    }

    /// FastAPI's `detail`: a sentence, or a list of field errors with messages.
    private static func detail(in body: Data) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else {
            return nil
        }
        if let text = object["detail"] as? String { return text }
        if let list = object["detail"] as? [[String: Any]],
           let message = list.first?["msg"] as? String {
            return message.replacingOccurrences(of: "Value error, ", with: "")
        }
        return nil
    }

    static let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }()

    static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .custom { decoder in
            let text = try decoder.singleValueContainer().decode(String.self)
            guard let date = ServerDate.parse(text) else {
                throw DecodingError.dataCorrupted(
                    .init(codingPath: decoder.codingPath, debugDescription: "Bad date \(text)")
                )
            }
            return date
        }
        return decoder
    }()
}

/// Server times are ISO 8601 with microseconds and an offset,
/// e.g. `2026-12-10T12:00:00.123456+00:00`.
enum ServerDate {
    static func parse(_ text: String) -> Date? {
        // ISO8601DateFormatter takes at most milliseconds; drop extra digits.
        let trimmed = text.replacingOccurrences(
            of: #"(\.\d{3})\d+"#, with: "$1", options: .regularExpression
        )
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withFraction.date(from: trimmed) { return date }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: trimmed)
    }
}
