// Separate test entry. It never submits a firewall rule or changes a port.
using System;
using System.Drawing;
using System.Windows.Forms;
using System.IO;

namespace SpiderFly.Yingdao {
    internal class CheckSetup {
        class Fake : WindowsRules {
            public bool Added,Rollback,Error;
            public override void AddRules(string ip) {Added=true;}
            public override void ResetRules() {Rollback=true;}
            public override int Verify() {
                if(Error)throw new SetupError("expected");
                return 9;
            }
        }
        static void Check(bool ok) {if(!ok) throw new Exception("failed test");}
        [STAThread] public static void Main() {
            var client=new Fake();
            Check(Link.Proof(new string('a',64),"account-one")=="201c07d47a12d68bd9a12a9d8e962e3730c463868047af1fd8cca0f5c2d21fdd");
            const string ip="192.168.110.237";
            Check(client.Apply(ip)==9 && client.Added && !client.Rollback);
            client.Error=true;
            try { client.Apply(ip); throw new Exception("expected failure"); }
            catch(SetupError) { Check(client.Rollback); }
            foreach(var wrong in new []{Config.Server,"127.0.0.1","::1","8.8.8.8","bad"}) {
                client.Added=false;
                try { client.Apply(wrong); throw new Exception("expected denial"); }
                catch(SetupError) {Check(!client.Added);}
            }
            WindowsRules.CheckWindows();
            foreach(bool allow in new[]{true,false}) {
                dynamic rule=client.RuleDefinition(ip,allow);
                string scope=rule.RemoteAddresses;
                Check(rule.Protocol==6 && rule.LocalPorts=="42581" && rule.Action==(allow?1:0));
                Check(((string)rule.LocalAddresses).StartsWith(ip));
                Check(allow?scope.StartsWith(Config.Server):scope.Contains("192.168.110.60") && scope.Contains("192.168.110.62"));
            }
            Application.EnableVisualStyles();
            using(var win=new SetupForm(false))
            using(var bmp=new Bitmap(win.Width,win.Height)){
                var handle=win.Handle;
                foreach(Control child in win.Controls) {
                    if(!(child is ProgressBar) && child.Text!="撤销配置") handle=child.Handle;
                }
                win.DrawToBitmap(bmp,new Rectangle(0,0,win.Width,win.Height));
                bmp.Save(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"setup-preview.png"),System.Drawing.Imaging.ImageFormat.Png);
            }
            Console.WriteLine("Setup checks passed (all changes simulated).");
        }
    }
}
