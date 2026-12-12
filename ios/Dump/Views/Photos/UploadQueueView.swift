import SwiftUI

/// How an album's uploads are going (TASK-10). Shown from the album screen (TASK-37).
struct UploadQueueView: View {
    let queue: UploadQueue

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 8) {
                    ProgressView(value: queue.progress)
                    Text(summary).font(.subheadline).foregroundStyle(.secondary)
                    if queue.isRunning {
                        Text("Keep Dump open until uploads finish.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                if queue.failedCount > 0 {
                    Button("Try \(queue.failedCount) failed again") { queue.retryFailed() }
                }
            }
            Section {
                ForEach(queue.items) { item in
                    HStack(spacing: 12) {
                        AssetThumbnail(id: item.id)
                            .frame(width: 48, height: 48)
                            .clipShape(RoundedRectangle(cornerRadius: 6))
                        status(item.state)
                    }
                }
            }
        }
        .navigationTitle("Uploads")
    }

    private var summary: String {
        var parts = ["\(queue.uploadedCount) of \(queue.items.count) uploaded"]
        if queue.rejectedCount > 0 { parts.append("\(queue.rejectedCount) not accepted") }
        if queue.failedCount > 0 { parts.append("\(queue.failedCount) failed") }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private func status(_ state: UploadQueue.State) -> some View {
        switch state {
        case .waiting:
            Label("Waiting", systemImage: "clock").foregroundStyle(.secondary)
        case let .uploading(share):
            ProgressView(value: share)
        case let .uploaded(alreadyThere):
            Label(alreadyThere ? "Already in the album" : "Uploaded", systemImage: "checkmark.circle.fill")
                .foregroundStyle(.green)
        case let .rejected(reason):
            Label(reason, systemImage: "xmark.circle").foregroundStyle(.orange)
        case let .failed(reason):
            Label(reason, systemImage: "exclamationmark.triangle").foregroundStyle(.red)
        }
    }
}
