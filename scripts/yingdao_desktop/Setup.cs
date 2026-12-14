using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Reflection;
[assembly: AssemblyTitle("SpiderFly 影刀一键配置")]
[assembly: AssemblyDescription("只为这台电脑配置与 SpiderFly 主控的影刀连接")]
[assembly: AssemblyProduct("SpiderFly")]
[assembly: AssemblyVersion("1.0.0.0")]

namespace SpiderFly.Yingdao {
    internal class SetupForm : Form {
        static readonly Color Green=Color.FromArgb(0,131,61);
        static readonly Color Ink=Color.FromArgb(29,48,40);
        static readonly Color Muted=Color.FromArgb(79,98,89);
        readonly Label heading,detail,note;
        readonly Button action,remove;
        readonly ProgressBar bar;
        WindowsRules rules;
        bool working, done;

        Label TextAt(string value,int x,int y,int w,int h,float size,bool bold, Color color) {
            var label=new Label {Text=value,ForeColor=color,Location=new Point(x,y),Size=new Size(w,h),
                Font=new Font("Microsoft YaHei UI",size,bold ? FontStyle.Bold : FontStyle.Regular),
                AutoEllipsis=true,TextAlign=ContentAlignment.MiddleLeft};
            Controls.Add(label);
            return label;
        }
        Button MakeButton(string value,int x,int y,int w,bool primary) {
            var button=new Button {Text=value,Location=new Point(x,y),Size=new Size(w,42),
                Font=new Font("Microsoft YaHei UI",10,FontStyle.Bold),BackColor=primary?Green:Color.White,
                ForeColor=primary?Color.White:Muted,FlatStyle=FlatStyle.Flat,Cursor=Cursors.Hand};
            button.FlatAppearance.BorderSize=0;
            Controls.Add(button);
            return button;
        }
        public SetupForm() : this(Config.IsHere(Config.Server)) {}
        internal SetupForm(bool isController) {
            SuspendLayout();
            Text="SpiderFly  ·  影刀一键配置";
            FormBorderStyle=FormBorderStyle.FixedDialog;
            MaximizeBox=false;
            StartPosition=FormStartPosition.CenterScreen;
            AutoScaleDimensions=new SizeF(96F,96F);
            AutoScaleMode=AutoScaleMode.Dpi;
            ClientSize=new Size(530,330);
            BackColor=Color.White;
            TextAt("SpiderFly    /    我的自动化",28,18,460,32,10,true,Green);
            heading=TextAt("在这台电脑上查看影刀计划",28,60,480,46,16,true,Ink);
            detail=TextAt("先打开影刀并登录，再点“一键配置”。\r\n只需配置一次，以后直接打开 SpiderFly 网页即可。",29,111,472,68,10.5f,false,Ink);
            note=TextAt("只允许主控 "+Config.Server+" 访问本机影刀端口。\r\n转发覆盖整个接口，工具退出后不驻留。",29,181,470,62,9.5f,false,Muted);
            bar=new ProgressBar {Location=new Point(30,244),Size=new Size(468,4),Style=ProgressBarStyle.Marquee,Visible=false};
            Controls.Add(bar);
            action=MakeButton("一键配置",315,264,184,true);
            remove=MakeButton("撤销配置",14,264,116,false);
            remove.Visible=false;
            action.Click+=(s,e)=>{ if(done) Open(); else Execute(false); };
            remove.Click+=(s,e)=>{
                if(MessageBox.Show(this,"停止主控读取本机影刀？已有的影刀计划会保留。","撤销配置",
                    MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)==DialogResult.Yes) Execute(true);
            };
            AcceptButton=action;
            FormClosing+=(s,e)=>{if(working && e.CloseReason==CloseReason.UserClosing)e.Cancel=true;};
            ResumeLayout();
            if(isController) {
                done=true;
                heading.Text="主控电脑无需配置";
                detail.Text="这台电脑可以直接查看本机影刀。请把配置工具放到需要查看计划的另一台电脑上运行。";
                note.Text="当前电脑没有新增任何网络规则。";
                action.Text="打开我的自动化";
                return;
            }
            rules=new WindowsRules();
            if(rules.Previous!=null) {
                heading.Text="已配置过这台电脑";
                detail.Text="如有换网、地址变更或无法读取，请先登录影刀，再点“检查并修复”。";
                remove.Visible=true;
                action.Text="检查并修复";
            }
        }
        void Open() {
            try {Process.Start(new ProcessStartInfo(Config.OpenPage){UseShellExecute=true});Close();}
            catch {MessageBox.Show(this,"请在浏览器中打开 "+Config.OpenPage,"打开 SpiderFly");}
        }
        async void Execute(bool undo) {
            if(working)return;
            heading.ForeColor=Ink;
            heading.Text=undo?"正在撤销配置":"正在检查本机影刀";
            detail.Text=undo?"正在撤销本工具创建的转发和防火墙规则。":"正在检查影刀登录状态和主控连接，请稍候。";
            note.Text="请保持影刀打开。";
            working=true;
            action.Enabled=remove.Enabled=false;
            bar.Visible=true;
            try {
                if(undo) {
                    bool notified=await Task.Run(()=>rules.Remove());
                    done=false;
                    heading.Text="已撤销本机配置";
                    detail.Text="已移除本工具的网络规则。影刀里的计划没有变更。";
                    note.Text=notified?"主控已停止读取。":"主控暂时未确认移除，本机转发已关闭。";
                    action.Text="重新配置";
                } else {
                    string ip=await Task.Run(()=>Link.Preflight());
                    heading.Text="主控正在核对计划";
                    detail.Text="正在配置本机连接，验证通过后即可查看。";
                    int count=await Task.Run(()=>rules.Apply(ip));
                    done=true;
                    heading.Text="配置成功";
                    detail.Text=count>0?"已核对 "+count+" 条影刀触发器。\r\n打开“我的自动化”即可按计划时间查看。":"已连接本机影刀。当前账号暂时没有触发器。";
                    note.Text="今后直接打开“我的自动化”即可。窗口关闭后配置仍然有效。";
                    action.Text="打开我的自动化";
                    heading.ForeColor=Green;
                }
            } catch(Exception ex) {
                done=false;
                heading.Text=undo?"未能完整撤销":"配置尚未完成";
                heading.ForeColor=Color.FromArgb(164,67,14);
                detail.Text=ex is SetupError ? ex.Message : "Windows 无法设置本机连接，请联系管理员检查防火墙和系统权限。";
                note.Text=rules.Previous!=null?"可使用下方按钮撤销本机配置。":"没有启用本工具的转发。检查后可重试。";
                action.Text="重试";
            } finally {
                working=false;
                action.Enabled=remove.Enabled=true;
                remove.Visible=rules.Previous!=null;
                bar.Visible=false;
            }
        }
        [STAThread] public static void Main() {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try {
                bool created;
                using (var mutex=new Mutex(true,@"Global\SpiderFly.YingdaoDesktop.Setup.1",out created)) {
                    if(!created){MessageBox.Show("配置工具已经打开，请返回原窗口。","SpiderFly");return;}
                    Application.Run(new SetupForm());
                }
            } catch(Exception ex) {MessageBox.Show(ex is SetupError?ex.Message:"无法打开配置工具，请联系管理员。","SpiderFly");}
        }
    }
}
