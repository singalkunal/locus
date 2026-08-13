import AmbientCore
import Foundation

/// Bounded in-memory sink for admitted `VisualCheckpointV1` DTOs.
/// No SQLite, files, Python, or network — Gate 5 native half only.
public actor BoundedAdmittedCheckpointSink: FrameSink {
    public nonisolated let contentMode: SinkContentMode = .visualCheckpoint

    public let capacity: Int
    private var checkpoints: [VisualCheckpointV1] = []
    private var rejectedWithoutCheckpoint = 0
    private var rejectedWhenFull = 0

    public init(capacity: Int = 8) {
        self.capacity = max(1, capacity)
    }

    public func consume(_ emission: FrameEmission) async throws {
        guard let checkpoint = emission.checkpoint else {
            rejectedWithoutCheckpoint += 1
            return
        }
        if checkpoints.count >= capacity {
            // Drop oldest to keep the sink bounded — never unbounded growth.
            checkpoints.removeFirst(checkpoints.count - capacity + 1)
            rejectedWhenFull += 1
        }
        checkpoints.append(checkpoint)
    }

    public func admittedCheckpoints() -> [VisualCheckpointV1] {
        checkpoints
    }

    public func count() -> Int {
        checkpoints.count
    }

    public func stats() -> (admitted: Int, rejectedEmpty: Int, trimmed: Int) {
        (checkpoints.count, rejectedWithoutCheckpoint, rejectedWhenFull)
    }
}
