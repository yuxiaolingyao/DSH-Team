"""Three bounded integration workloads. Invoke explicitly, never during unit tests."""
import engine, team, program, json
BASE=engine.HOME/"qualification"


def item(name,prompt,role="research",file=None):
    task=dict(name=name,role=role,prompt=prompt+" 只返回简短结论，限120字，不访问网络。")
    if file:
        task.update(outputs=[file],quality=["python" if file.endswith(".py") else "json"])
        task["prompt"]+=f" 必须直接用写文件工具创建 {file}，不执行命令。"
    else:
        task["prompt"]+=" 仅文字，不使用工具。"
    return task


def software():
    contract="实现 Python 的 quota.allocate(total, count)，返回按顺序分配的整数列表，余数优先给前面。仅接受非负整数 total 和正整数 count，拒绝布尔值，非法统一 ValueError。"
    return contract,[
        item("design","定义契约与不变量。"),item("implement","按目标写最短完整实现。","build","quota.py"),
        item("tests","独立编写 unittest 测试含非法输入。不要运行。","build","test_quota.py"),
        item("boundary","列举三种极端边界及预期。"),item("cost","分析合理实现的复杂度与风险。"),
        item("examples","给出调用示例及预期。"),item("abuse","提出防止大输入耗尽内存的策略。")]


def research():
    sources="""根据提供的三份官方资料摘要，比较工作区与模型续接。只按 A/B/C 引用，禁止补造信息。
A https://git-scm.com/docs/git-worktree 同仓库支持多个工作树，元数据部分共享，lock 防止工作树被清理。
B https://github.com/openai/symphony/blob/main/SPEC.md 每个 issue 有独立路径，重试复用，路径限于指定根目录。
C https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md 使用 --session-id，工作目录不同会拒绝恢复，仍需持久会话。"""
    questions=["分析 Git 隔离范围","分析 Symphony 的重试","说明 DSH 必要条件","反驳固定路径必然续接",
               "比较 A 与 B 的管理单元","审查把工作树锁当进程互斥锁的风险","根据 B C 提出恢复验证"]
    return sources,[item("source"+str(i),q) for i,q in enumerate(questions)]


def pack():
    return "模拟整合包。唯一物品 ore、ingot，2 ore 合成 1 ingot，首个任务 collect 收集 4 ore，第二个 forge 制作 2 ingot，依赖 collect。",[
        item("items",'写 JSON 数组，仅包含两个物品 ID 字符串，按目标顺序。',"build","items.json"),
        item("recipe",'写 JSON 对象，input 和 output 各为物品ID到整数数量的映射。',"build","recipe.json"),
        item("quests",'写 JSON 数组，每个对象含 id,item,count,needs。needs 为前置任务 ID 数组。',"build","quests.json"),
        item("balance","推导完成任务所需最小资源，收集不消耗物品。"),item("assets","列出两个物品所需纹理路径。"),
        item("compat","给出 ID 冲突检测策略。"),item("checks","给出循环依赖和资源可达性测试。")]


def submit(name):
    goal,items=globals()[name]()
    project=BASE/name
    project.mkdir(exist_ok=True,parents=True)
    result=program.team_program(str(project),goal,items,320000,"qualify-"+name,False)
    (project/"batch.txt").write_text(result["id"])
    print(name,result,flush=True)


if __name__=="__main__":
    for name in ["software","research","pack"]:
        submit(name)
