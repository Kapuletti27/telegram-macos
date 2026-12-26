import LoomAssetWire
import PlatformServices

public extension IsolatedHelper {
    static let loomAssets = IsolatedHelper(name: "LoomAssetService", operations: LoomAssetServiceInterface.Operation.allCases.map { operation in
        IsolatedOperation(id: operation.isolatedID, maximumRequestBytes: operation.maxInputBytes + LoomAssetEnvelope.headerBytes,
                          maximumReplyBytes: operation.maxReplyBytes + LoomAssetEnvelope.headerBytes, timeLimit: operation.executionSeconds,
                          validateRequest: { LoomAssetEnvelope.decode($0).map { $0.kind == .request && $0.operation == operation } ?? false },
                          validateReply: { reply, request in
                              guard let sent = LoomAssetEnvelope.decode(request) else { return false }
                              return LoomAssetWireMessage.decodeReply(reply, expectedOperation: operation, requestId: sent.requestId, generation: sent.generation) != nil
                          })
    }, maximumConcurrentRequests: 2)
}

public extension LoomAssetServiceInterface.Operation {
    var isolatedID: IsolatedOperationID { IsolatedOperationID(rawValue: UInt32(rawValue)) }
}
