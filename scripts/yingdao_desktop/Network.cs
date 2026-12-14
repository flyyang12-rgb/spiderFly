using System;
using System.IO;
using System.Diagnostics;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace SpiderFly.Yingdao {
    internal class SetupError : Exception {
        public SetupError(string message) : base(message) {}
    }

    internal static class Config {
        // Compiled for the intended controller. No network-provided commands or addresses.
        public const string Server = "192.168.110.61";
        public const int Port = 42581;
        public const string Home = "http://" + Server + ":8383/";
        public const string OpenPage = Home + "#my-automations";
        public static bool LocalIPv4(string ip) {
            IPAddress addr;
            if (!IPAddress.TryParse(ip, out addr) || addr.AddressFamily!=AddressFamily.InterNetwork || addr.ToString()!=ip) return false;
            byte[] b=addr.GetAddressBytes();
            return b[0]==10 || (b[0]==172 && b[1]>=16 && b[1]<=31) || (b[0]==192 && b[1]==168);
        }
        public static bool IsHere(string ip) {
            foreach (var nic in NetworkInterface.GetAllNetworkInterfaces()) {
                if (nic.OperationalStatus!=OperationalStatus.Up) continue;
                foreach (var item in nic.GetIPProperties().UnicastAddresses)
                    if (item.Address.ToString()==ip) return true;
            }
            return false;
        }
        public static string ExceptServer() {
            byte[] lo=IPAddress.Parse(Server).GetAddressBytes(), hi=(byte[])lo.Clone();
            if (lo[3]==0 || lo[3]==255) throw new SetupError("主控地址不正确。");
            lo[3]--; hi[3]++;
            return "0.0.0.1-"+new IPAddress(lo)+","+new IPAddress(hi)+"-255.255.255.254";
        }
    }

    internal static class Link {
        public static Json Read(string url, string device, string proof=null) {
            var req = (HttpWebRequest)WebRequest.Create(url);
            req.Proxy=null; req.KeepAlive=false; req.AllowAutoRedirect=false;
            req.Timeout=10000; req.ReadWriteTimeout=8000; req.UseDefaultCredentials=false;
            if (device!=null) {
                req.Method="POST"; req.ContentLength=0;
                req.Headers.Add("X-SpiderFly-Desktop", device);
                if(proof!=null) req.Headers.Add("X-SpiderFly-Account", proof);
            }
            using (var reply=(HttpWebResponse)req.GetResponse()) {
                if (reply.StatusCode!=HttpStatusCode.OK || !reply.ContentType.StartsWith("application/json",StringComparison.OrdinalIgnoreCase))
                    throw new SetupError("收到的响应不正确，请确认主控和影刀版本。");
                using(var stream=reply.GetResponseStream())
                using(var bytes=new MemoryStream()) {
                    var buffer=new byte[8192]; int n;
                    while((n=stream.Read(buffer,0,buffer.Length))>0) {
                        if(bytes.Length+n>4194304) throw new SetupError("影刀列表过大，请联系管理员。");
                        bytes.Write(buffer,0,n);
                    }
                    var parser=new JavaScriptSerializer { MaxJsonLength=4194304 };
                    return parser.Deserialize<Json>(Encoding.UTF8.GetString(bytes.ToArray()));
                }
            }
        }
        static Json Local(string path) {
            try {
                var json=Read("http://127.0.0.1:42500/api/v1/"+path,null);
                if (Equals(json["Code"],0)) return (Json)json["Data"];
            } catch(Exception) {}
            throw new SetupError("请先在本机打开影刀并登录，然后重试。如果影刀已打开，请确认客户端支持本机读取。");
        }
        public static string Preflight() {
            if(Config.IsHere(Config.Server)) throw new SetupError("这台电脑是 SpiderFly 主控，已能直接读取影刀，无需配置。");
            if(!Equals(Local("account/current")["LoggedIn"],true))
                throw new SetupError("影刀尚未登录。登录后点“重试”即可。");
            if(!Local("triggers?kind=all").ContainsKey("Items"))
                throw new SetupError("未识别影刀计划列表，请检查客户端版本。");
            try {
                Json meta=Read(Config.Home+"api/yingdao-lan/info",null);
                string peer=(string)meta["peer"];
                if(!Equals(meta["service"],"SpiderFly-Yingdao/1") || !Equals(meta["port"],Config.Port) ||
                   !Equals(meta["controller"],false) || !Config.LocalIPv4(peer) || !Config.IsHere(peer) || peer==Config.Server)
                    throw new SetupError("未能确认当前电脑的局域网地址。请直连办公网络，关闭代理后重试。");
                return peer;
            } catch(SetupError) {throw;}
              catch(Exception) {throw new SetupError("暂时无法连接 SpiderFly。请确认已连上办公网络，且主控已经更新并启动。");}
        }
        internal static string Proof(string id,string user) {
            using(var hash=new HMACSHA256(Encoding.ASCII.GetBytes(id))) {
                return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(user))).Replace("-","").ToLowerInvariant();
            }
        }
        public static int Verify(string id) {
            var account=Local("account/current");
            if(!Equals(account["LoggedIn"],true) || !account.ContainsKey("UserId") || String.IsNullOrEmpty(account["UserId"] as string))
                throw new SetupError("请先在这台电脑登录影刀客户端。");
            var proof=Proof(id,(string)account["UserId"]);
            for(int attempt=0;attempt<3;attempt++) {
                try {
                    var reply=Read(Config.Home+"api/yingdao-lan/verify",id,proof);
                    if(Equals(reply["verified"],true)) return Convert.ToInt32(reply["count"]);
                } catch(WebException ex) {
                    using(var reply=ex.Response as HttpWebResponse) {
                        if(reply!=null && reply.StatusCode==HttpStatusCode.Conflict)
                            throw new SetupError("该地址已经登记过另一台电脑，请联系管理员核对。");
                        if(reply!=null && reply.StatusCode==HttpStatusCode.PreconditionFailed)
                            throw new SetupError("主控读到的影刀账号与当前电脑不一致，请核对网络及影刀账号。");
                    }
                }
                if(attempt<2) Thread.Sleep(1000);
            }
            throw new SetupError("主控没有读到本机影刀。请确认影刀仍已登录，两台电脑可以互访，然后重试。");
        }
    }

    // The wizard runs once. Windows owns the forwarding rule after it exits.
    internal class WindowsRules {
        const string Key=@"SOFTWARE\SpiderFly\YingdaoDesktop";
        const string ProxyKey=@"SYSTEM\CurrentControlSet\Services\PortProxy\v4tov4\tcp";
        const string Target="127.0.0.1/42500";
        const string Group="SpiderFly.YingdaoDesktop";
        public string Device;
        public string Previous;
        public WindowsRules() {
            using(var key=Registry.LocalMachine.OpenSubKey(Key)) {
                if(key!=null) {
                    Device=key.GetValue("Device") as string;
                    Previous=key.GetValue("Address") as string;
                }
            }
            if(Device==null) {
                byte[] bytes=new byte[32];
                using(var rng=RandomNumberGenerator.Create()) rng.GetBytes(bytes);
                Device=BitConverter.ToString(bytes).Replace("-","").ToLowerInvariant();
            }
            if(!System.Text.RegularExpressions.Regex.IsMatch(Device,@"\A[a-f0-9]{64}\z") ||
               (Previous!=null && !Config.LocalIPv4(Previous))) throw new SetupError("原配置不完整，请联系管理员核对。");
        }
        void Save(string ip) {
            using(var key=Registry.LocalMachine.CreateSubKey(Key)) {
                key.SetValue("Device",Device);
                if(ip==null) key.DeleteValue("Address",false);
                else key.SetValue("Address",ip);
            }
            Previous=ip;
        }
        static string Route(string ip) {
            using(var key=Registry.LocalMachine.OpenSubKey(ProxyKey))
                return key==null ? null : key.GetValue(ip+"/"+Config.Port) as string;
        }
        static void Forward(string ip,bool add) {
            if (!Config.LocalIPv4(ip) || ip==Config.Server) throw new SetupError("无法确认本机地址。");
            if (add && Route(ip)!=null) throw new SetupError("本机转发端口已被占用，没有覆盖原规则。");
            if (!add && Route(ip)!=Target) throw new SetupError("原转发规则已改变，请联系管理员核对。");
            var args="interface portproxy "+(add?"add":"delete")+" v4tov4 listenaddress="+ip+" listenport="+Config.Port;
            if (add) args+=" connectaddress=127.0.0.1 connectport=42500";
            var start=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"netsh.exe"),args+" protocol=tcp");
            start.UseShellExecute=false; start.CreateNoWindow=true; start.WorkingDirectory=Environment.SystemDirectory;
            using(var p=Process.Start(start)) {
                if(!p.WaitForExit(12000) || p.ExitCode!=0 || Route(ip)!=(add?Target:null))
                    throw new SetupError("Windows 未能完成端口配置，请联系管理员检查 IP Helper 和系统策略。");
            }
        }
        static dynamic Firewall() {
            return Activator.CreateInstance(Type.GetTypeFromProgID("HNetCfg.FwPolicy2"));
        }
        internal static void CheckWindows() {
            using(var helper=new ServiceController("iphlpsvc")) {
                if(helper.Status!=ServiceControllerStatus.Running)
                    throw new SetupError("Windows 的 IP Helper 服务未运行，请联系管理员。");
            }
            dynamic fw=Firewall();
            foreach(int type in new[]{1,2,4}) {
                if(!fw.FirewallEnabled[type])
                    throw new SetupError("Windows 防火墙未全部启用，无法确保只有主控能访问，请联系管理员。");
            }
            if((int)fw.LocalPolicyModifyState!=0)
                throw new SetupError("当前电脑的网络规则由组织管理，请联系管理员。");
        }
        string Name(string ip,bool allow) {
            return Group+"."+Device.Substring(0,12)+"."+ip+(allow?".Controller":".BlockOthers");
        }
        internal object RuleDefinition(string ip,bool allow) {
            string name=Name(ip,allow);
            dynamic rule=Activator.CreateInstance(Type.GetTypeFromProgID("HNetCfg.FwRule"));
            rule.Name=name;
            rule.Description="SpiderFly 本机影刀连接（仅指定主控）";
            rule.Grouping=Group;
            rule.Protocol=6;
            rule.LocalAddresses=ip;
            rule.LocalPorts=Config.Port.ToString();
            rule.RemoteAddresses=allow ? Config.Server : Config.ExceptServer();
            rule.Direction=1;
            rule.Profiles=Int32.MaxValue;
            rule.Action=allow ? 1 : 0;
            rule.Enabled=true;
            return rule;
        }
        void FirewallRule(string ip,bool allow,bool add) {
            dynamic fw=Firewall();
            string name=Name(ip,allow);
            if(!add) {
                // Rules.Remove is a no-op if no such name exists.
                fw.Rules.Remove(name);
                return;
            }
            dynamic rule=RuleDefinition(ip,allow);
            fw.Rules.Add(rule);
            dynamic saved=fw.Rules.Item(name);
            if(!saved.Enabled || saved.Action!=(allow?1:0) || saved.Protocol!=6 ||
               saved.LocalPorts!=Config.Port.ToString() || saved.RemoteAddresses=="*")
                throw new SetupError("无法确认 Windows 的访问限制。");
        }
        public virtual void ResetRules() {
            string ip=Previous;
            if(ip==null) return;
            if(Route(ip)==Target) Forward(ip,false);
            else if(Route(ip)!=null) throw new SetupError("配置已被其他程序修改，未覆盖或删除原转发。");
            FirewallRule(ip,true,false);
            FirewallRule(ip,false,false);
            Save(null);
        }
        public virtual void AddRules(string ip) {
            CheckWindows();
            if(Previous!=null && Previous!=ip && Route(ip)!=null)
                throw new SetupError("新地址的端口已被占用，原配置保留。");
            if(Previous==null && Route(ip)!=null)
                throw new SetupError("本机 42581 端口已配置其他用途，未覆盖。");
            if(Route("0.0.0.0")!=null) throw new SetupError("本机 42581 端口已被占用，请联系管理员。");
            foreach(var endpoint in IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners()) {
                if(endpoint.Port!=Config.Port) continue;
                if((endpoint.Address.Equals(IPAddress.Any) || endpoint.Address.Equals(IPAddress.IPv6Any) ||
                    endpoint.Address.ToString()==ip) && !(Previous==ip && Route(ip)==Target))
                    throw new SetupError("42581 端口已被其他程序使用。");
            }
            if(Previous!=null) ResetRules();
            Save(ip);
            try {
                FirewallRule(ip,false,true);
                FirewallRule(ip,true,true);
                Forward(ip,true);
            } catch {
                ResetRules();
                throw;
            }
        }
        public virtual int Verify() {return Link.Verify(Device);}
        public int Apply(string ip) {
            if(!Config.LocalIPv4(ip) || ip==Config.Server) throw new SetupError("无法确认当前电脑地址。");
            AddRules(ip);
            try {return Verify();}
            catch {
                try {ResetRules();}
                catch {throw new SetupError("连接检查未通过，且未能完整撤销。请再次打开工具，选择“撤销配置”。");}
                throw;
            }
        }
        public bool Remove() {
            ResetRules();
            try {return Equals(Link.Read(Config.Home+"api/yingdao-lan/remove",Device)["removed"],true);}
            catch {return false;}
        }
    }
}
