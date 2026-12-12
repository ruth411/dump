import Foundation

/// Sends one HTTP request. A protocol so tests can answer without a network.
protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

extension HTTPTransport {
    /// Sends a request body, reporting the share of it sent so far (0...1).
    /// Without a way to watch the bytes go, reports done once answered.
    func upload(
        _ request: URLRequest, body: Data, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> (Data, HTTPURLResponse) {
        var request = request
        request.httpBody = body
        let reply = try await send(request)
        progress(1)
        return reply
    }
}

/// The real network, through `URLSession`.
struct URLSessionTransport: HTTPTransport {
    var session: URLSession = .shared

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        return (data, try Self.http(response))
    }

    func upload(
        _ request: URLRequest, body: Data, progress: @escaping @Sendable (Double) -> Void
    ) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.upload(
            for: request, from: body, delegate: UploadProgress(report: progress)
        )
        return (data, try Self.http(response))
    }

    private static func http(_ response: URLResponse) throws -> HTTPURLResponse {
        guard let http = response as? HTTPURLResponse else {
            throw APIError.transport("Not an HTTP response")
        }
        return http
    }
}

/// Passes on how much of an upload's body has been sent.
private final class UploadProgress: NSObject, URLSessionTaskDelegate, Sendable {
    let report: @Sendable (Double) -> Void

    init(report: @escaping @Sendable (Double) -> Void) {
        self.report = report
    }

    func urlSession(
        _: URLSession, task _: URLSessionTask, didSendBodyData _: Int64,
        totalBytesSent sent: Int64, totalBytesExpectedToSend expected: Int64
    ) {
        guard expected > 0 else { return }
        report(min(1, Double(sent) / Double(expected)))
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

    /// Sends a multipart form and decodes the JSON reply (TASK-10).
    func upload<Reply: Decodable>(
        _ path: String,
        form: MultipartForm,
        accessToken: String?,
        progress: @escaping @Sendable (Double) -> Void,
        as _: Reply.Type = Reply.self
    ) async throws -> Reply {
        var request = request("POST", path, accessToken: accessToken)
        request.setValue(form.contentType, forHTTPHeaderField: "Content-Type")
        let data = try await checked {
            try await transport.upload(request, body: form.finished(), progress: progress)
        }
        do {
            return try Self.decoder.decode(Reply.self, from: data)
        } catch {
            throw APIError.transport("Unexpected reply: \(error)")
        }
    }

    private func sendRaw(
        _ method: String,
        _ path: String,
        body: (any Encodable)?,
        accessToken: String?
    ) async throws -> Data {
        var request = request(method, path, accessToken: accessToken)
        if let body {
            request.httpBody = try Self.encoder.encode(body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return try await checked { try await transport.send(request) }
    }

    private func request(_ method: String, _ path: String, accessToken: String?) -> URLRequest {
        var request = URLRequest(url: baseURL.appending(path: path))
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let accessToken {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    /// The reply's body if the status is 2xx; otherwise the matching `APIError`.
    private func checked(
        _ exchange: () async throws -> (Data, HTTPURLResponse)
    ) async throws -> Data {
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await exchange()
        } catch let error as APIError {
            throw error
        } catch is CancellationError {
            throw CancellationError()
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
