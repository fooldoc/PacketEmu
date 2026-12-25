// Make a single, conditional macOS network preferences transaction. In
// particular, never enable a previously disabled PAC URL during restoration.
import Foundation
import SystemConfiguration
import Security

typealias Settings = [String: Any]
let enabled = kSCPropNetProxiesProxyAutoConfigEnable as String
let url = kSCPropNetProxiesProxyAutoConfigURLString as String
let keys = [enabled, url]
let flags = [kSCPropNetProxiesHTTPEnable, kSCPropNetProxiesHTTPSEnable, kSCPropNetProxiesSOCKSEnable,
             kSCPropNetProxiesProxyAutoDiscoveryEnable, kSCPropNetProxiesProxyAutoConfigEnable]

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(message.utf8))
    exit(1)
}

let name = "PacketEmu" as CFString

func apply(_ input: Settings, to prefs: SCPreferences) {
    let change = input["op"] as? String
    let writing = change == "start" || change == "restore"
    if writing && !SCPreferencesLock(prefs, true) { fail("未获准修改网络设置，请检查系统权限") }
    defer { if writing { SCPreferencesUnlock(prefs) } }
    SCPreferencesSynchronize(prefs)
    guard let current = SCNetworkSetCopyCurrent(prefs),
          let services = SCNetworkSetCopyServices(current) as? [SCNetworkService] else {
        fail("无法读取当前网络位置")
    }
    let primary = SCDynamicStoreCreate(nil, name, nil, nil).flatMap {
        SCDynamicStoreCopyValue($0, "State:/Network/Global/IPv4" as CFString) as? Settings
    }?["PrimaryService"] as? String
    var items: [Settings] = []
    for service in services {
        guard let id = SCNetworkServiceGetServiceID(service) as String?,
              let title = SCNetworkServiceGetName(service) as String?,
              let proto = SCNetworkServiceCopyProtocol(service, kSCNetworkProtocolTypeProxies) else { continue }
        var config = SCNetworkProtocolGetConfiguration(proto) as? Settings ?? [:]
        let saved = config.filter { keys.contains($0.key) }
        if !writing {
            if SCNetworkServiceGetEnabled(service) && SCNetworkProtocolGetEnabled(proto) {
                items.append(["id": id, "name": title, "primary": id == primary, "previous": saved])
            }
            continue
        }
        guard id == input["service"] as? String else { continue }
        guard let target = input["url"] as? String,
              target.range(of: #"^http://127\.0\.0\.1:[0-9]+/[a-f0-9]{32}\.pac$"#, options: .regularExpression) != nil,
              let previous = input["previous"] as? Settings else { fail("无效的本地自动代理地址") }
        if change == "start" {
            guard (saved as NSDictionary).isEqual(to: previous),
                  !flags.contains(where: { (config[$0 as String] as? NSNumber)?.boolValue == true }),
                  SCNetworkServiceGetEnabled(service), SCNetworkProtocolGetEnabled(proto) else {
                fail("此网络已有代理或配置已改变，请使用专用端口")
            }
            config[enabled] = 1
            config[url] = target
        } else {
            guard config[url] as? String == target else { return }
            for key in keys { config[key] = previous[key] }
        }
        guard SCNetworkProtocolSetConfiguration(proto, config as CFDictionary),
              SCPreferencesCommitChanges(prefs), SCPreferencesApplyChanges(prefs) else {
            fail("无法应用 Mac 自动代理设置，请检查系统权限")
        }
        return
    }
    if writing { fail("找不到原网络服务，请检查当前网络位置") }
    FileHandle.standardOutput.write(try! JSONSerialization.data(withJSONObject: items))
}

func main() throws {
    guard let line = readLine(),
          var request = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? Settings else {
        fail("无效的网络配置请求")
    }
    let writing = ["start", "restore"].contains(request["op"] as? String ?? "")
    var auth: AuthorizationRef?
    if writing && AuthorizationCreate(nil, nil, [], &auth) != errAuthorizationSuccess {
        fail("无法请求系统网络配置权限")
    }
    defer { if let auth { AuthorizationFree(auth, []) } }
    guard let prefs = writing ? SCPreferencesCreateWithAuthorization(nil, name, nil, auth)
                              : SCPreferencesCreate(nil, name, nil) else { fail("无法打开 Mac 网络配置") }
    apply(request, to: prefs)
    if request["op"] as? String == "start" {
        // Keep this session for its own rollback only. No lock is held during capture.
        // EOF also restores settings if the worker crashes or the app is force quit.
        signal(SIGPIPE, SIG_IGN)
        print("READY")
        fflush(stdout)
        _ = readLine()
        request["op"] = "restore"
        apply(request, to: prefs)
    }
}
try main()
