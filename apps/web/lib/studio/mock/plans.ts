// Fictional sample plans for the mock data source. All names, places and stories are invented.
import type { AspectRatio, Character, Plan, Scene } from "../types";

type SceneSeed = [
  title: string,
  description: string,
  seconds: number,
  camera: string,
  characterIds: string[],
  dialogue: [speaker: string, text: string][],
  dependsOn: number | null,
];

function scenesFrom(seeds: SceneSeed[], prefix: string): Scene[] {
  return seeds.map(([title, description, seconds, camera, characterIds, dialogue, dependsOn], i) => ({
    id: `${prefix}-s${i + 1}`,
    index: i + 1,
    title,
    description,
    seconds,
    camera,
    characterIds,
    dialogue: dialogue.map(([speaker, text]) => ({ speaker, text })),
    dependsOn,
  }));
}

export function banhMiPlan(projectId: string, version: number, approved: boolean): Plan {
  const characters: Character[] = [
    {
      id: "linh",
      name: "Linh",
      role: "Cô bé bán bánh mì, 10 tuổi",
      appearance: "Tóc buộc hai bên, áo bà ba xanh nhạt, tạp dề kẻ ô đỏ",
      voice: "Giọng nữ trẻ, miền Bắc, tươi sáng",
    },
    {
      id: "muop",
      name: "Mướp",
      role: "Chú mèo mướp biết nói",
      appearance: "Mèo mướp vằn xám, mắt hổ phách, đeo khăn đỏ",
      voice: "Giọng nam trầm, hài hước",
    },
  ];
  const scenes = scenesFrom(
    [
      ["Phố cổ lúc sáng sớm", "Toàn cảnh phố cổ, mái ngói rêu, sương sớm.", 4, "Toàn cảnh, máy lia chậm", [], [], null],
      ["Linh dọn xe bánh mì", "Linh xếp bánh lên xe, hơi nóng bốc lên.", 6.5, "Trung cảnh", ["linh"], [["Linh", "Hôm nay mình phải bán hết mẻ bánh này!"]], null],
      ["Mướp nhảy lên quầy", "Chú mèo nhảy lên quầy, hít hà ổ bánh.", 5, "Trung cận", ["muop"], [["Mướp", "Bánh mì hôm nay thơm quá!"]], 2],
      ["Cận mặt: mèo cất tiếng", "Linh tròn mắt nhìn Mướp.", 3.5, "Cận cảnh, hai nhân vật", ["linh", "muop"], [["Linh", "Mèo… biết nói sao?"]], 3],
      ["Khách xếp hàng, ngạc nhiên", "Hàng người dài, ai cũng muốn nghe mèo kể chuyện.", 7, "Toàn cảnh", ["linh", "muop"], [["Mướp", "Mua hai ổ, tặng một câu chuyện!"]], null],
      ["Phố lên đèn", "Đèn lồng sáng, hai bạn vẫy tay chào khách.", 6, "Trung cảnh, ngược sáng", ["linh", "muop"], [], 5],
      ["Linh đếm tiền, mỉm cười", "Linh đếm tiền dưới ánh đèn.", 5, "Cận cảnh tay", ["linh"], [["Linh", "Cảm ơn cậu, Mướp."]], null],
      ["Mướp biến mất sau mái ngói", "Bóng mèo khuất sau mái ngói dưới trăng.", 5, "Toàn cảnh, máy nâng", ["muop"], [["Mướp", "Mai gặp lại nhé!"]], null],
    ],
    projectId,
  );
  return {
    projectId,
    version,
    approved,
    aspectRatio: "9:16",
    targetSeconds: 42,
    logline: "Một cô bé bán bánh mì ở phố cổ phát hiện chú mèo của mình biết nói và biết kể chuyện.",
    characters,
    scenes,
  };
}

export function xeBuytPlan(projectId: string, version: number, approved: boolean): Plan {
  const characters: Character[] = [
    {
      id: "tu",
      name: "Ông Tư",
      role: "Tài xế xe buýt sắp nghỉ hưu",
      appearance: "Tóc bạc, áo đồng phục xanh, kính lão",
      voice: "Giọng nam lớn tuổi, miền Nam, ấm",
    },
    {
      id: "mai",
      name: "Mai",
      role: "Nữ sinh lớp 12",
      appearance: "Áo dài trắng, ba lô vàng, áo mưa trong suốt",
      voice: "Giọng nữ trẻ, miền Nam, nhỏ nhẹ",
    },
  ];
  const scenes = scenesFrom(
    [
      ["Bến xe đêm mưa", "Bến xe vắng, mưa rơi dưới đèn đường.", 5, "Toàn cảnh", [], [], null],
      ["Mai chạy kịp chuyến cuối", "Mai chạy qua vũng nước, vẫy tay.", 6, "Trung cảnh, máy theo", ["mai"], [["Mai", "Chú ơi, chờ cháu với!"]], null],
      ["Ông Tư mở cửa", "Ông Tư mỉm cười, cửa xe mở.", 5.5, "Trung cận", ["tu"], [["Ông Tư", "Lên đi cháu, chuyến cuối rồi."]], 2],
      ["Trong xe vắng", "Đèn vàng, ghế trống, hai người ngồi gần cửa.", 6, "Toàn cảnh trong xe", ["tu", "mai"], [], null],
      ["Mai kể chuyện thi trượt", "Mai nhìn ra cửa kính đọng nước.", 5, "Cận cảnh", ["mai"], [["Mai", "Cháu trượt rồi chú ạ."]], 4],
      ["Ông Tư kể chuyện ngày xưa", "Ông Tư cười hiền qua gương chiếu hậu.", 6.5, "Cận cảnh qua gương", ["tu"], [["Ông Tư", "Chú cũng từng trượt ba lần đấy."]], 4],
      ["Mưa tạnh, phố sáng", "Xe chạy qua phố vừa tạnh mưa.", 5.5, "Toàn cảnh, flycam", [], [], null],
      ["Mai xuống xe, vẫy chào", "Mai bước xuống, quay lại vẫy tay.", 5.5, "Trung cảnh", ["tu", "mai"], [["Mai", "Cảm ơn chú, mai cháu thi lại!"]], 4],
    ],
    projectId,
  );
  return {
    projectId,
    version,
    approved,
    aspectRatio: "16:9",
    targetSeconds: 45,
    logline: "Trên chuyến xe buýt cuối cùng, một bác tài già giúp cô nữ sinh vượt qua thất bại.",
    characters,
    scenes,
  };
}

const TEMPLATE_BEATS: [string, string, string][] = [
  ["Mở đầu", "Giới thiệu bối cảnh và nhân vật chính.", "Toàn cảnh"],
  ["Gặp gỡ", "Nhân vật chính gặp người bạn đồng hành.", "Trung cảnh"],
  ["Biến cố", "Một trở ngại bất ngờ xuất hiện.", "Trung cận"],
  ["Cao trào", "Hai nhân vật cùng vượt qua thử thách.", "Cận cảnh"],
  ["Hòa giải", "Khoảnh khắc lắng đọng sau thử thách.", "Trung cảnh"],
  ["Kết thúc", "Hình ảnh khép lại câu chuyện.", "Toàn cảnh, máy nâng"],
];
const TEMPLATE_WEIGHTS = [0.14, 0.18, 0.16, 0.2, 0.16, 0.16];

/** Deterministic six-scene plan for projects created in the mock Studio. */
export function templatePlan(
  projectId: string,
  idea: string,
  aspectRatio: AspectRatio,
  targetSeconds: number,
  version: number,
): Plan {
  const durations = TEMPLATE_WEIGHTS.map((w) => Math.round(w * targetSeconds * 2) / 2);
  const drift = targetSeconds - durations.reduce((a, b) => a + b, 0);
  durations[durations.length - 1] = (durations.at(-1) ?? 0) + drift;
  const subject = idea.trim().replace(/\s+/g, " ").slice(0, 80);
  const scenes = TEMPLATE_BEATS.map(([title, beat, camera], i) => {
    const characterIds = i === 0 || i === 5 ? ["chinh"] : ["chinh", "ban"];
    const scene: Scene = {
      id: `${projectId}-s${i + 1}`,
      index: i + 1,
      title,
      description: `${beat} (${subject})`,
      seconds: durations[i] ?? 0,
      camera,
      characterIds,
      dialogue: i === 1 ? [{ speaker: "Bạn đồng hành", text: "Mình đi cùng cậu nhé!" }] : [],
      dependsOn: i === 2 ? 2 : i === 3 ? 3 : null,
    };
    return scene;
  });
  return {
    projectId,
    version,
    approved: false,
    aspectRatio,
    targetSeconds,
    logline: subject,
    characters: [
      {
        id: "chinh",
        name: "Nhân vật chính",
        role: "Người dẫn dắt câu chuyện",
        appearance: "Đạo diễn sẽ mô tả theo ý tưởng của bạn",
        voice: "Giọng nữ trẻ, miền Bắc",
      },
      {
        id: "ban",
        name: "Bạn đồng hành",
        role: "Người bạn đồng hành",
        appearance: "Đạo diễn sẽ mô tả theo ý tưởng của bạn",
        voice: "Giọng nam trẻ, miền Nam",
      },
    ],
    scenes,
  };
}
