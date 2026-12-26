import Foundation
#if os(macOS)
import IsolatedXPC
private typealias AssetHost = XPCIsolatedHelper
#else
import IsolatedProcess
private typealias AssetHost = ProcessIsolatedHelper
#endif
import LoomAssetCore
import LoomAssetContract
import PlatformServices

public enum LoomAssetHelperService {
    public static func run() -> Never {
        AssetHost.run(.loomAssets, work: answer)
    }

    public static func answer(_ request: IsolatedHelperRequest, isCancelled: () -> Bool) -> Result<Data, IsolatedFailureCode> {
        LoomAssetProcessor.answer(request.payload).map(Result.success) ?? .failure(.malformedInput)
    }
}
