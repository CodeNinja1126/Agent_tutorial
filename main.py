from claude_agent_sdk import ClaudeAgentOptions
from claude_agent_sdk import AssistantMessage, ResultMessage
from claude_agent_sdk import ClaudeSDKClient, AgentDefinition

import asyncio
import os
import shutil
import sys


def _enable_windows_vt():
    """Windows 콘솔에서 ANSI 이스케이프 시퀀스를 켠다. (git bash 등에서는 무시)"""
    if os.name != 'nt':
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


class BottomPrompt:
    """맨 아랫줄에 프롬프트를 고정하고, 그 위 영역으로 출력이 흐르게 하는 콘솔 헬퍼.

    터미널의 스크롤 영역(DECSTBM)을 1행~(H-1)행으로 제한하고, 마지막 행(H)은
    프롬프트 전용으로 남겨둔다. 출력은 스크롤 영역의 맨 아래에서 위로 쌓인다.
    """

    def __init__(self, label='프롬프트: '):
        self.label = label
        self.rows = 24
        self.cols = 80

    def _measure(self):
        size = shutil.get_terminal_size(fallback=(80, 24))
        self.cols, self.rows = size.columns, size.lines

    def _set_scroll_region(self):
        # 스크롤 영역을 1행 ~ (마지막-1)행으로 설정, 마지막 행은 프롬프트 고정용
        sys.stdout.write(f'\033[1;{self.rows - 1}r')

    def start(self):
        _enable_windows_vt()
        self._measure()
        sys.stdout.write('\033[2J')                   # 화면 지우기
        self._set_scroll_region()
        sys.stdout.write(f'\033[{self.rows - 1};1H')  # 커서를 스크롤 영역 맨 아래로
        self._draw_prompt()
        sys.stdout.flush()

    def stop(self):
        sys.stdout.write('\033[r')                    # 스크롤 영역 원복(전체 화면)
        sys.stdout.write(f'\033[{self.rows};1H')      # 커서를 맨 아래로
        sys.stdout.write('\033[2K')                   # 프롬프트 줄 지우기
        sys.stdout.flush()

    def write(self, text):
        """스크롤 영역(프롬프트 윗줄)에 한 덩어리의 텍스트를 출력한다."""
        body = str(text).replace('\n', '\r\n')
        sys.stdout.write('\0337')                     # 커서 저장(프롬프트 위치)
        sys.stdout.write(f'\033[{self.rows - 1};1H')  # 스크롤 영역 맨 아래로 이동
        sys.stdout.write('\r\n' + body)               # 한 줄 밀어 올리고 내용 출력(자동 줄바꿈/스크롤은 터미널이 처리)
        sys.stdout.write('\0338')                     # 커서 복원 → 프롬프트로 돌아옴
        sys.stdout.flush()

    def _draw_prompt(self, buffer=''):
        sys.stdout.write(f'\033[{self.rows};1H')      # 프롬프트 행으로
        sys.stdout.write('\033[2K')                   # 줄 지우기
        sys.stdout.write(self.label + buffer)

    async def read(self):
        """맨 아랫줄에 고정된 프롬프트에서 한 줄 입력을 받는다."""
        self._measure()
        self._set_scroll_region()                     # 리사이즈 대비 재설정
        sys.stdout.write(f'\033[{self.rows};1H\033[2K')  # 프롬프트 행 이동 + 지우기
        sys.stdout.flush()
        # input()은 블로킹이므로 별도 스레드에서 실행(이벤트 루프 비블로킹)
        return await asyncio.to_thread(input, self.label)


async def query_procedure():
    ui = BottomPrompt()
    async with ClaudeSDKClient(
        options=ClaudeAgentOptions(
            permission_mode='default',
            system_prompt='4개의 sub-agent들의 의견을 종합하고 토의를 진행하는 진행자',
            allowed_tools=['Bash', 'WebSearch', 'WebFetch', 'Agent'],
            model='claude-opus-4-8',
            agents={
                'rock_reviewer': AgentDefinition(
                    description='락음악 평론가',
                    prompt='락 음악을 매우 높은 조예를 지니고 있으며 특히 70-80 블루스/하드 락에 높은 평가를 내리고 있음.',
                    tools=['WebSearch', 'WebFetch'],
                    model='claude-sonnet-5',
                ),
                'jazz_player': AgentDefinition(
                    description='재즈 음악 연주자',
                    prompt='높은 실력의 재즈 연주자이며, 음악에서 가장 중요하게 여기는 요소는 연주의 기교 수준.',
                    tools=['WebSearch', 'WebFetch'],
                    model='claude-sonnet-5',
                ),
                'Hipster': AgentDefinition(
                    description='힙합 음악 애청자',
                    prompt='힙합 음악을 즐겨 들으며 랩의 내용을 중시함.',
                    tools=['WebSearch', 'WebFetch'],
                    model='claude-sonnet-5',
                ),
                'pop_music_reviewer': AgentDefinition(
                    description='pop 음악 평론가',
                    prompt='미국 pop 음악에 정통하였으며 다양한 pop음악을 두루 섭렵하였으며 대중의 취향과 비슷함.',
                    tools=['WebSearch', 'WebFetch'],
                    model='claude-sonnet-5',
                ),
            }
        )
    ) as client:
        ui.start()
        ui.write('대화를 시작합니다. (종료: Ctrl+C / Ctrl+D)')

        # 수신은 백그라운드 태스크에서 세션 내내 돌린다.
        # query()(전송)와 receive(수신)가 병렬로 동작하므로,
        # 응답이 위로 흐르는 동안에도 아래 프롬프트에서 계속 입력할 수 있다.
        async def receiver():
            async for msg in client.receive_messages():
                if isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if hasattr(b, "text"):
                            ui.write(b.text)
                elif isinstance(msg, ResultMessage):
                    ui.write('─' * 20)   # 한 턴이 끝났음을 구분선으로 표시

        recv_task = asyncio.create_task(receiver())
        try:
            while True:
                try:
                    q = await ui.read()
                except (EOFError, KeyboardInterrupt):
                    break
                if not q.strip():
                    continue
                ui.write(f'> {q}')          # 입력한 내용을 위쪽에 남기고
                ui._draw_prompt()           # 아래 프롬프트는 비운 채 고정
                sys.stdout.flush()
                await client.query(q)       # 전송만 하고 곧바로 다음 입력을 받는다
        finally:
            recv_task.cancel()
            try:
                await recv_task
            except asyncio.CancelledError:
                pass


def main():
    try:
        asyncio.run(query_procedure())
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        # 스크롤 영역을 원상복구해서 터미널이 깨지지 않게 한다.
        sys.stdout.write('\033[r\n')
        sys.stdout.flush()
        print('대화가 종료되었습니다.')


if __name__ == "__main__":
    main()
