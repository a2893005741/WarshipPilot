"""Native expedition task: collect finished expeditions and redeploy.

Behaviour follows the original 收远征 (see dev_tools/legacy_extract/policies.json):

    港区, finished badge on 出征     -> tap 出征
    港区, no badge                   -> done
    出征-出征 / 战役 / 演习 / 决战   -> tap 远征 tab
    出征-远征                        -> wait 1 s, tap the first lit "收取奖励"
                                        (slot rows x=387/280/172/66, y=812),
                                        none lit -> 返回
    战斗结果 (= expedition result)   -> tap to continue
    继续远征 dialog (newer game)     -> 确认 (redeploy) or 取消
    anything else                    -> original default handling

After everything is collected the task (new, not in the original) walks every
chapter of 出征-远征 once and reads the countdown of each fleet still away, so
the scheduler can come back exactly when the next expedition finishes. A
finished expedition met on any chapter during that walk is collected too.

Every step is decided from a fresh screenshot; nothing is replayed blindly.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import time

import cv2
import numpy as np

from module.base.timer import Timer
from module.expedition import timer as countdown
from module.expedition.memory import TimerMemory, chapter_key
from module.ui import assets
from module.ui.navigation import UI, GameStuckError, UnknownPageError
from module.vision import color

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger('warship.expedition')

# --- assets (portrait script coordinates unless noted) -------------------------
FINISHED_BADGE = '83|934|2D59FF'          # 收远征: 港区 && CmpColorEx(...) == 1
SLOTS = (387, 280, 172, 66)               # 收远征: CmpColor(x, 812, "27DBFF", 0.9)
SLOT_Y, SLOT_COLOR = 812, '27DBFF'
OTHER_TABS = ('出征-出征', '出征-战役', '出征-演习', '出征-决战')
RESULT_PAGES = ('战斗结果', '远征完成')

# Newer game: "继续远征 / 是否使用该编队继续远征" after the result screen.
# Templates and the confirm-button colour come from the v0.4 live run
# (screen coordinates, 1280x720); buttons measured on the same frames.
CONTINUE_CONFIRM = assets.Button('继续远征-确认', 198, 368, 'v0.4 live: 固定延时点击(198,368)', jitter=0)
CONTINUE_CANCEL = assets.Button('继续远征-取消', 198, 592, 'evidence/expedition-list-after-collect.png', jitter=0)


def _template(name):
    image = cv2.imdecode(np.fromfile(ROOT / 'assets/game' / name, np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


CONTINUE_TEMPLATES = ((390, 190, _template('expedition-continue-title.png')),
                      (515, 315, _template('expedition-continue-question.png')))
CONTINUE_BUTTON_PIXEL = ((450, 445), (231, 194, 32))  # (X, Y), RGB of the yellow 确认

# Chapter list on 出征-远征: the selected chapter sits at screen y≈395; tapping
# the entry above (y 315) / below (y 484) moves exactly one chapter, and a tap
# past the first/last chapter changes nothing (measured on the live game).
CHAPTER_PREV = assets.Button('上一章', 303, 90, 'live 远征章节列表 (120,315)', jitter=0)
CHAPTER_NEXT = assets.Button('下一章', 176, 90, 'live 远征章节列表 (120,484)', jitter=0)
MAX_CHAPTERS = 30
CHAPTER_REACT = 3.0  # seconds to wait for the list to react to a chapter tap
CHAPTER_POLL = 0.25
CHAPTER_STILL = 3    # polls without change before the list counts as settled


def chapter_signature(image):
    """The selected chapter tile (label + chapter art, fixed at y≈395).

    The whole chapter column is a poor signature: the highlight stays put
    and only small labels shift, so neighbouring chapters differed by just
    2.5 (mean grey) on live frames. The tile differs by >= 17 between any two
    chapters and by 0 between frames of the same chapter.
    """
    return cv2.cvtColor(image[368:424, 28:286], cv2.COLOR_RGB2GRAY).astype(np.int16)


def same_chapter(a, b):
    return float(np.abs(a - b).mean()) < 6


def continue_dialog(image):
    for x, y, template in CONTINUE_TEMPLATES:
        h, w = template.shape[:2]
        score = cv2.matchTemplate(image[y:y + h, x:x + w], template, cv2.TM_CCOEFF_NORMED)[0, 0]
        if score < 0.96:
            return False
    (X, Y), rgb = CONTINUE_BUTTON_PIXEL
    return bool(np.all(np.abs(image[Y, X].astype(int) - rgb) < 35))


def collectable_slot(image):
    for x in SLOTS:
        if color.cmp_color(image, x, SLOT_Y, SLOT_COLOR, 0.9) >= 0:
            return x
    return None


@dataclass
class ExpeditionResult:
    collected: int = 0
    redeployed: int = 0
    inputs: int = 0
    pages: list = field(default_factory=list)
    remaining: list = None   # seconds left per fleet away; None = not surveyed
    unreadable: int = 0      # running countdowns that could not be read
    chapters: list = field(default_factory=list)  # per chapter: (seconds, unreadable)
    mode: str = ''           # full walk / partial re-read / memory only
    rewards: list = field(default_factory=list)  # recorded expedition reward dicts


class Expedition(UI):
    def __init__(self, device, redeploy=True, timeout=600, survey=True, survey_dir=None, memory_file=None,
                 clock=None, stats=None, sample_exact=False, **kwargs):
        super().__init__(device, **kwargs)
        self.redeploy = redeploy
        self.timeout = timeout
        self.survey = survey
        self.survey_dir = survey_dir
        self.memory = TimerMemory.load(memory_file) if memory_file else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.stats = stats
        self.sample_exact = sample_exact
        self.collected_keys = []

    def step_chapter(self, button, image):
        """Tap a neighbouring chapter; (new image, whether the chapter changed).

        The list reacts with a delay (live: well over 0.5 s), so first wait
        for the chapter column to differ from before the tap, then for it to
        stop moving. No change within CHAPTER_REACT means first/last chapter.
        """
        before = chapter_signature(image)
        # A tap that lands while the list is still easing out can be lost:
        # only a second unanswered tap means first/last chapter.
        for _ in range(2):
            self.click(button, '远征章节')
            self.result.inputs += 1
            for _ in range(int(CHAPTER_REACT / CHAPTER_POLL)):
                self.sleep(CHAPTER_POLL)
                image = self.screenshot().image
                signature = chapter_signature(image)
                if not same_chapter(signature, before):
                    return self.settle_chapters(image, signature), True
        return image, False

    def settle_chapters(self, image, signature):
        """Wait until the chapter column stays still for CHAPTER_STILL polls."""
        still = 0
        for _ in range(20):
            self.sleep(CHAPTER_POLL)
            image = self.screenshot().image
            current = chapter_signature(image)
            still = still + 1 if same_chapter(current, signature) else 0
            if still >= CHAPTER_STILL:
                break
            signature = current
        return image

    def keep_survey_frame(self, index, image):
        """log/expedition-survey/NN.jpg: what each chapter looked like when read."""
        if self.survey_dir is None:
            return
        try:
            if index == 1:
                self.survey_dir.mkdir(parents=True, exist_ok=True)
                for old in self.survey_dir.glob('*.jpg'):
                    old.unlink()
            ok, data = cv2.imencode('.jpg', cv2.cvtColor(image, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                data.tofile(str(self.survey_dir / f'{index:02d}.jpg'))
        except OSError as exc:
            log.warning('survey frame not saved: %s', exc)

    def _sync_slot_override(self, chapter: int, slot_num: int, dur=None, rew=None, item=None):
        if self.stats is None:
            return
        from module.stats.catalog import get_expedition
        spec = get_expedition(chapter, slot_num)
        exp_id = spec.id if spec else f'{chapter}-{slot_num}'
        needs_dur = dur is not None and (spec is None or dur != spec.duration_minutes)
        needs_rew = rew is not None and (spec is None or rew != (spec.fuel, spec.ammo, spec.steel, spec.bauxite))
        needs_item = item is not None and (spec is None or item != (spec.item_id, spec.item_count))
        if needs_dur or needs_rew or needs_item:
            self.stats.upsert_expedition_override(
                exp_id,
                duration_minutes=dur if needs_dur else None,
                fuel=rew[0] if needs_rew else None,
                ammo=rew[1] if needs_rew else None,
                steel=rew[2] if needs_rew else None,
                bauxite=rew[3] if needs_rew else None,
                item_id=item[0] if needs_item else None,
                item_count=item[1] if needs_item else None,
            )

    def _calibrate_chapter_frame(self, image) -> list[str]:
        """Calibrate catalog durations/rewards/items from a settled chapter page and list running IDs."""
        if self.stats is None:
            return []
        try:
            from module.stats.catalog import get_expedition
            from module.stats.ocr import scan_expedition_chapter
            scan = scan_expedition_chapter(image)
            if scan is None:
                return []
            chapter = scan['chapter']
            running = []
            for item in scan['slots']:
                slot_num = item['slot']
                spec = get_expedition(chapter, slot_num)
                exp_id = spec.id if spec else f'{chapter}-{slot_num}'
                if item['state'] == 'running':
                    running.append(exp_id)
                self._sync_slot_override(
                    chapter,
                    slot_num,
                    dur=item['duration_minutes'],
                    rew=item['rewards'],
                    item=item.get('item'),
                )
            return running
        except Exception as exc:
            log.warning('expedition chapter calibration skipped: %s', exc)
            return []

    def survey_chapters(self, image):
        """Read every chapter's countdowns, first to last.

        Returns [(chapter key, seconds, unreadable)] per chapter, or None when
        a finished expedition or another page turned up; the main loop then
        handles the screen first.
        """
        for _ in range(MAX_CHAPTERS):
            image, moved = self.step_chapter(CHAPTER_PREV, image)
            if self.get_current_page(self.frame) != '出征-远征':
                return None
            if not moved:
                break
        else:
            raise GameStuckError('远征章节列表无法回到第一章')
        walked = []
        active_ids = []
        for _ in range(MAX_CHAPTERS):
            if collectable_slot(image) is not None:
                return None
            found, missed = countdown.running(image)
            walked.append((chapter_key(chapter_signature(image)), found, missed))
            active_ids.extend(self._calibrate_chapter_frame(image))
            self.keep_survey_frame(len(walked), image)
            image, moved = self.step_chapter(CHAPTER_NEXT, image)
            if self.get_current_page(self.frame) != '出征-远征':
                return None
            if not moved:
                if self.stats is not None:
                    try:
                        self.stats.set_active_expeditions(active_ids, updated_at=self.clock())
                    except Exception as exc:
                        log.warning('active expedition state save skipped: %s', exc)
                return walked
        raise GameStuckError('远征章节数量超出预期，停止翻页')

    def reread_collected(self, image, now):
        """Re-read only the chapters collected on this run, using the memory
        for the rest. False = memory not trustworthy (walk everything);
        None = another screen turned up (main loop first); True = done."""
        memory = self.memory
        targets = [memory.index_of(key) for key in self.collected_keys]
        if None in targets:
            log.info('collected chapter not in timer memory; full walk')
            return False
        if not memory.overdue(now) <= set(targets):
            log.info('remembered fleet overdue but not collected; full walk')
            return False
        current = memory.index_of(chapter_key(chapter_signature(image)))
        if current is None:
            return False
        targets = sorted(set(targets), key=lambda t: abs(t - current))
        for target in targets:
            while current != target:
                button = CHAPTER_PREV if target < current else CHAPTER_NEXT
                image, moved = self.step_chapter(button, image)
                if self.get_current_page(self.frame) != '出征-远征':
                    return None
                if not moved:
                    return False
                current += -1 if target < current else 1
            if memory.index_of(chapter_key(chapter_signature(image))) != target:
                return False
            if collectable_slot(image) is not None:
                return None
            memory.update(target, now, *countdown.running(image))
        memory.save()
        return True

    def update_timers(self, image):
        """Set result.remaining from a partial re-read or a full walk.
        Returns False when another screen turned up first."""
        now = self.clock()
        memory = self.memory
        if memory is not None and memory.usable(now) and self.collected_keys:
            done = self.reread_collected(image, now)
            if done is None:
                return False
            if done:
                self.from_memory(now, 'partial')
                return True
            image = self.screenshot().image
        walked = self.survey_chapters(image)
        if walked is None:
            return False
        if memory is None:
            memory = TimerMemory()
        memory.rebuild(now, walked)
        memory.save()
        self.memory = memory
        self.from_memory(now, 'full')
        return True

    def from_memory(self, now, mode):
        self.result.remaining = self.memory.remaining(now)
        self.result.unreadable = self.memory.unreadable
        self.result.chapters = self.memory.view(now)
        self.result.mode = mode
        log.info('expedition countdowns (%s) %s, unreadable %d', mode, self.result.remaining,
                 self.result.unreadable)

    def leave_home(self):
        """After tapping 出征, wait for 港区 to go away instead of tapping again."""
        for _ in range(int(CHAPTER_REACT / CHAPTER_POLL)):
            self.sleep(CHAPTER_POLL)
            if self.get_current_page(self.screenshot()) != '港区':
                return

    def _identify_slot_target(self, image, slot_num: int) -> tuple[int, int]:
        """Identify (chapter, slot) on 出征-远征 before tapping collect."""
        try:
            from module.stats.ocr import match_expedition_chapter, read_list_slot_item, read_list_slot_rewards
            chapter = match_expedition_chapter(image) or 0
            if chapter and self.stats is not None:
                base = read_list_slot_rewards(image, slot_num - 1)
                item = read_list_slot_item(image, slot_num - 1)
                self._sync_slot_override(chapter, slot_num, rew=base, item=item)
            return chapter, slot_num
        except Exception as exc:
            log.warning('expedition target identify skipped: %s', exc)
            return 0, slot_num

    def _record_reward(self, image, target, result: ExpeditionResult):
        """Read exact rewards from 远征完成 and persist them into stats store."""
        chapter, slot_num = target if target else (0, 0)
        try:
            from module.stats.ocr import is_expedition_reward_page, read_expedition_reward
            if not is_expedition_reward_page(image):
                return
            fallback_item_id = None
            if chapter and slot_num and self.stats is not None:
                ov = self.stats.get_expedition_override(f'{chapter}-{slot_num}')
                if ov is not None and ov.get('item_id') is not None:
                    fallback_item_id = ov['item_id']
            reading = read_expedition_reward(
                image, chapter=chapter, slot=slot_num, fallback_item_id=fallback_item_id
            )
            if reading is None:
                self.sleep(0.25)
                retry_frame = self.screenshot()
                if is_expedition_reward_page(retry_frame.image):
                    reading = read_expedition_reward(
                        retry_frame.image, chapter=chapter, slot=slot_num, fallback_item_id=fallback_item_id
                    )
            if reading is None:
                log.warning('expedition reward numbers unreadable on result screen')
                return
            when = self.clock()
            if self.stats is not None:
                record = self.stats.record_expedition(
                    chapter=chapter,
                    slot=slot_num,
                    fuel=reading.fuel,
                    ammo=reading.ammo,
                    steel=reading.steel,
                    bauxite=reading.bauxite,
                    great_success=reading.great_success,
                    recorded_at=when,
                    item_id=reading.item_id,
                    item_name=reading.item_name,
                    item_count=reading.item_count,
                )
            else:
                record = {
                    'chapter': chapter,
                    'slot': slot_num,
                    'greatSuccess': reading.great_success,
                    'fuel': reading.fuel,
                    'ammo': reading.ammo,
                    'steel': reading.steel,
                    'bauxite': reading.bauxite,
                    'total': reading.fuel + reading.ammo + reading.steel + reading.bauxite,
                    'itemId': reading.item_id,
                    'itemName': reading.item_name,
                    'itemCount': reading.item_count,
                }
            result.rewards.append(record)
            item_note = f' {reading.item_name}x{reading.item_count}' if reading.item_id and reading.item_count > 0 else ''
            log.info(
                'expedition reward %d-%d%s: +%d/%d/%d/%d%s',
                chapter, slot_num,
                ' (great)' if reading.great_success else '',
                reading.fuel, reading.ammo, reading.steel, reading.bauxite,
                item_note,
            )
        except Exception as exc:
            log.warning('expedition reward record skipped: %s', exc)

    def _maybe_sample_exact_resources(self, result: ExpeditionResult):
        """Optionally tap 港区 resource bar to sample exact integer balances before returning."""
        if not self.sample_exact or self.stats is None:
            return
        try:
            now = self.clock()
            age = self.stats.last_exact_age_seconds(now)
            if result.collected == 0 and age is not None and age < 900:
                return
            from module.stats.ocr import (
                HOME_RESOURCE_CLICK_POS,
                RESOURCE_DETAIL_CLOSE_POS,
                is_resource_detail_popup,
                read_resource_detail_exact,
            )
            self.device.click(*HOME_RESOURCE_CLICK_POS)
            reading = None
            for _ in range(12):
                self.sleep(0.25)
                frame = self.screenshot()
                if is_resource_detail_popup(frame.image):
                    reading = read_resource_detail_exact(frame.image)
                    if reading is not None:
                        break
            if reading is not None:
                self.stats.record_snapshot(
                    reading.fuel,
                    reading.ammo,
                    reading.steel,
                    reading.bauxite,
                    precision='exact',
                    source='resource_detail',
                    raw_texts=reading.raw_texts,
                    recorded_at=self.clock(),
                    min_interval_seconds=0,
                )
                log.info('exact home resources recorded: %d/%d/%d/%d',
                         reading.fuel, reading.ammo, reading.steel, reading.bauxite)
            self.device.click(*RESOURCE_DETAIL_CLOSE_POS)
            for _ in range(8):
                self.sleep(0.25)
                frame = self.screenshot()
                if not is_resource_detail_popup(frame.image):
                    break
        except Exception as exc:
            log.warning('exact resource detail sampling skipped: %s', exc)

    def run(self):
        result = self.result = ExpeditionResult()  # live view for the runner
        deadline = Timer(self.timeout).start()
        unknown = 0
        last_action, repeats = None, 0
        empty_visits = 0     # 远征 page with nothing to collect while 港区 still shows the badge
        pending = False      # a slot was tapped, its result screen not seen yet
        pending_target = None  # (chapter, slot) for the pending collection
        settled = False      # waited once on the current 远征 list (original: delay 1000)
        while True:
            if deadline.reached():
                raise GameStuckError('远征任务超时')
            frame = self.screenshot()
            image = frame.image
            page = self.get_current_page(frame)
            if not result.pages or result.pages[-1] != page:
                result.pages.append(page)
                log.info('page %s', page)
            if page != '出征-远征':
                settled = False

            if continue_dialog(image):
                if self.redeploy:
                    self.click(CONTINUE_CONFIRM, '继续远征')
                    result.redeployed += 1
                else:
                    self.click(CONTINUE_CANCEL, '不继续远征')
                action = ('dialog', self.redeploy)
            elif page == '港区':
                finished = color.cmp_points(image, FINISHED_BADGE, 0.9)
                if not finished and (not self.survey or result.remaining is not None):
                    self._maybe_sample_exact_resources(result)
                    log.info('no finished expedition; collected %d, remaining %s', result.collected, result.remaining)
                    return result
                if not finished and not self.collected_keys and self.memory is not None:
                    now = self.clock()
                    if self.memory.usable(now) and not self.memory.overdue(now):
                        self.from_memory(now, 'memory')  # nothing changed since the last reading
                        self._maybe_sample_exact_resources(result)
                        return result
                if finished and empty_visits >= 2:
                    raise GameStuckError('港区仍显示远征完成，但各章节都没有可收取的远征')
                # With a finished expedition the game opens 出征-远征 on its chapter.
                self.click(assets.SORTIE, '有远征完成' if finished else '查看远征倒计时')
                self.leave_home()
                action = ('港区', '出征')
            elif page in OTHER_TABS:
                self.click(assets.TAB_EXPEDITION, page)
                action = (page, '远征标签')
            elif page == '出征-远征':
                if not settled:
                    # Original waits 1 s for the list to settle before reading slots.
                    self.sleep(1.0)
                    settled = True
                    continue
                slot = collectable_slot(image)
                if slot is not None:
                    # The game moves on to the next finished chapter by itself;
                    # remember this one to re-read its new countdown afterwards.
                    self.collected_keys.append(chapter_key(chapter_signature(image)))
                    slot_num = SLOTS.index(slot) + 1
                    pending_target = self._identify_slot_target(image, slot_num)
                    self.click(assets.Button('收取奖励', slot, SLOT_Y, '收远征', jitter=3), f'槽位{slot_num}')
                    pending = True
                    action = ('出征-远征', slot)
                elif self.survey and result.remaining is None:
                    if self.update_timers(image):
                        action = ('出征-远征', '章节读取')
                    else:
                        action = ('出征-远征', '章节中断')
                else:
                    empty_visits += 1
                    self.click(assets.BACK, '没有可收取的远征')
                    action = ('出征-远征', '返回')
                settled = False
            elif page in RESULT_PAGES:
                if pending:
                    result.collected += 1
                    self._record_reward(image, pending_target, result)
                    pending = False
                    pending_target = None
                    empty_visits = 0
                self.click(assets.CONTINUE, page)
                action = (page, '继续')
            elif page is not None and self.handle_default(page):
                action = (page, 'default')
            elif (ev := self.handle_event_exit(frame)) is not None:
                action = (ev, 'event_exit')
            else:
                action = None
                unknown += 1
                if unknown >= 30:
                    raise UnknownPageError(f'连续{unknown}帧无法识别页面，停止输入')
            if action is not None:
                unknown = 0
                result.inputs += 1
            repeats = repeats + 1 if action is not None and action == last_action else 0
            last_action = action
            if repeats >= 6:
                raise GameStuckError(f'{action} 重复{repeats + 1}次画面无变化')
            self.sleep(self.interval)
